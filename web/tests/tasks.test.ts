import { expect, test } from 'bun:test'
import { get } from 'svelte/store'
import { createTasks } from '../src/lib/tasks'
import { prepareAction, taskRequest } from '../src/lib/task-api'
import { accessRecord, eventPage } from '../src/lib/task-models'
import type { Fetcher } from '../src/lib/api'
import { batchReviewTargets, turnHandoffMatches, turnHandoffSource, turnHandoffTargets } from '../src/lib/task-recap'
import { pause } from './task-fixture'

const access = { mode: 'control', task_access: true, context: 'a'.repeat(64),
  scopes: ['agent.instances:read', 'agent.sessions:read', 'agent.sessions:write', 'agent.turns:cancel'] } as const
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const signal = new AbortController().signal
const detail = { session_id: 'session-a', instance_id: 'alpha', name: 'task', project_id: 'fixed', status: 'idle',
  online: true, controllable: true, frozen: false, active_turn_id: '' }
const receipt = { request_id: 'request-a', instance_id: 'alpha', session_id: '', status: 'queued', name: 'task' }

function fixture(extra?: Fetcher): Fetcher {
  return async (url, options) => {
    const path = String(url)
    if (options?.method === 'POST' && extra) return extra(url, options)
    if (path === '/web/api/access') return json({ data: access })
    if (path.includes('/instances?')) return json({ data: [{ instance_id: 'alpha', online: true, session_capacity: 4 }] })
    if (path.includes('/task-sessions?')) return json({ data: [{ ...detail, updated_at: 1700000000, category: 'idle', latest_turn: null }], next_cursor: '' })
    if (path.includes('/sessions?')) return json({ data: [detail] })
    if (path.includes('/session-operations?')) return json({ data: [], next_cursor: '' })
    if (path.includes('/sessions/session-a/turns?')) return json({ data: [], next_cursor: '' })
    if (path === '/web/api/session-requests/request-a') return json({ data: receipt })
    if (path.includes('/events?')) return json({ data: [], next_cursor: 0 })
    if (path === '/web/api/sessions/session-a') return json({ data: detail })
    throw new Error('unexpected route')
  }
}

test('task access fails closed for contradictory or malformed authority', () => {
  expect(accessRecord(access).task_access).toBeTrue()
  for (const change of [{ context: '' }, { mode: 'unknown' }, { scopes: ['admin'] }, { mode: 'read_only' }, { task_access: 'yes' }]) {
    expect(() => accessRecord({ ...access, ...change })).toThrow()
  }
})

test('prompt and target are frozen, bounded in UTF8, with no browser bearer token', async () => {
  const action = prepareAction('send', 'session-a', 'inspect', accessRecord(access))
  let sent: RequestInit | undefined
  await taskRequest(action.path, signal, (async (_url, init) => { sent = init; return json({ data: {} }, 202) }) as Fetcher, action)
  expect(sent).toMatchObject({ credentials: 'same-origin', redirect: 'error', method: 'POST', body: '{"prompt":"inspect"}' })
  expect(sent?.headers).toMatchObject({ 'X-ABR-Context': access.context, 'Idempotency-Key': action.key })
  expect(JSON.stringify(sent)).not.toContain('Bearer')
  expect(Object.isFrozen(action)).toBeTrue()
  expect(() => prepareAction('send', 'session-a', '字'.repeat(6000), accessRecord(access))).toThrow()
  expect(() => prepareAction('create', '../alpha', 'task', accessRecord(access))).toThrow()
  expect(() => prepareAction('send', 'session-a', 'inspect', accessRecord({ ...access, scopes: access.scopes.slice(0, 2) }))).toThrow()
})

test('events are ordered and bound to the selected session, not HTML or claimed success', () => {
  const event = { cursor: 1, event_id: 'event-a', session_id: 'session-a', instance_id: 'alpha', turn_id: 'turn-a',
    kind: 'message.delta', payload: { text: '<img src=x onerror=alert(1)>', chunk_index: 0, chunk_count: 1, truncated: true } }
  const result = eventPage({ data: [event], next_cursor: 1 }, 'session-a', 0)
  expect(result.data[0].text).toContain('<img')
  expect(result.data[0].truncated).toBeTrue()
  expect(() => eventPage({ data: [event, event], next_cursor: 1 }, 'session-a', 0)).toThrow()
  expect(() => eventPage({ data: [event], next_cursor: 1 }, 'other', 0)).toThrow()
  expect(() => eventPage({ data: [], next_cursor: 9 }, 'session-a', 0)).toThrow()
})

test('lost response locks new mutations; explicit retry keeps target, body and key', async () => {
  const calls: RequestInit[] = []
  const tasks = createTasks({ fetcher: fixture(async (_url, options) => {
    calls.push(options!)
    if (calls.length === 1) throw new Error('private upstream diagnostic')
    return json({ data: receipt }, 202)
  }) })
  try {
    await tasks.refresh()
    await tasks.act('create', 'alpha', 'task')
    expect(get(tasks).outcome).toBe('unknown')
    expect(get(tasks).problem).not.toContain('private')
    await tasks.act('create', 'alpha', 'different')
    expect(calls.length).toBe(1)
    await tasks.retry()
    expect(calls.length).toBe(2)
    expect(calls[1].body).toBe(calls[0].body)
    expect(calls[1].headers).toEqual(calls[0].headers)
    expect(get(tasks).outcome).toBe('accepted')
    expect(get(tasks).receipt?.status).toBe('queued')
  } finally { tasks.dispose() }
})

test('new invalid input cannot inherit a previous accepted receipt', async () => {
  let calls = 0
  const tasks = createTasks({ fetcher: fixture(async () => { calls++; return json({ data: receipt }, 202) }) })
  try {
    await tasks.refresh()
    await tasks.act('create', 'alpha', 'task')
    expect(get(tasks).outcome).toBe('accepted')
    await tasks.act('create', 'alpha', '字'.repeat(100))
    expect(calls).toBe(1)
    expect(get(tasks)).toMatchObject({ outcome: 'rejected', receipt: null, pending: null })
    expect(get(tasks).problem).toContain('校验')
  } finally { tasks.dispose() }
})

test('pending lock prevents a second create and never retries automatically', async () => {
  let calls = 0
  const tasks = createTasks({ fetcher: fixture(async () => {
    calls++; await new Promise((resolve) => setTimeout(resolve, 10)); return json({ data: receipt }, 202)
  }) })
  try {
    await tasks.refresh()
    const first = tasks.act('create', 'alpha', 'task')
    await tasks.act('create', 'alpha', 'task')
    await first
    expect(calls).toBe(1)
  } finally { tasks.dispose() }
})

test('read failure clears sensitive facts; disposal prevents late publications', async () => {
  let failing = false
  const tasks = createTasks({ fetcher: async (url, options) => failing ? json({}, 403) : fixture()(url, options) })
  await tasks.refresh()
  await tasks.open('session-a')
  expect(get(tasks).detail?.session_id).toBe('session-a')
  failing = true
  await tasks.refresh()
  expect(get(tasks)).toMatchObject({ detail: null, access: null, sessions: [], events: null })
  tasks.dispose()
  await tasks.refresh()
  expect(get(tasks).access).toBeNull()
})

test('malformed accepted response remains unknown, never a fabricated success', async () => {
  const tasks = createTasks({ fetcher: fixture(async () => json({ data: { ...receipt, instance_id: 'beta' } }, 202)) })
  try {
    await tasks.refresh()
    await tasks.act('create', 'alpha', 'task')
    expect(get(tasks).outcome).toBe('unknown')
    expect(get(tasks).receipt).toBeNull()
  } finally { tasks.dispose() }
})

test('an unknown submission is never replayed under a different login context', async () => {
  let changed = false, posts = 0
  const base = fixture(async () => { posts++; throw new Error('lost') })
  const tasks = createTasks({ fetcher: async (url, options) => String(url) === '/web/api/access' && changed
    ? json({ data: { ...access, context: 'b'.repeat(64) } }) : base(url, options) })
  try {
    await tasks.refresh()
    await tasks.act('create', 'alpha', 'task')
    changed = true
    await tasks.retry()
    expect(posts).toBe(1)
    expect(get(tasks).outcome).toBe('unknown')
    expect(get(tasks).pending).toBeNull()
    await tasks.refresh()
    await tasks.act('create', 'alpha', 'different')
    expect(posts).toBe(1)
  } finally { tasks.dispose() }
})

test('whole write deadline expires despite continuous response bytes and never auto-replays', async () => {
  let calls = 0
  const tasks = createTasks({ timeoutMs: 15, fetcher: fixture(async (_url, init) => {
    calls++
    return new Response(new ReadableStream({ async pull(controller) {
      await new Promise((resolve) => setTimeout(resolve, 2))
      if (init?.signal?.aborted) { controller.error(new DOMException('aborted', 'AbortError')); return }
      controller.enqueue(new TextEncoder().encode(' '))
    } }), { status: 202, headers: { 'Content-Type': 'application/json' } })
  }) })
  try {
    await tasks.refresh()
    await tasks.act('create', 'alpha', 'task')
    expect(get(tasks)).toMatchObject({ busy: false, outcome: 'unknown', receipt: null })
    expect(calls).toBe(1)
  } finally { tasks.dispose() }
})

test('a disposed task pane cannot publish a late read or issue a write', async () => {
  let release: () => void = () => undefined
  const waiting = new Promise<void>((resolve) => { release = resolve })
  let calls = 0
  const tasks = createTasks({ fetcher: async (url, options) => { calls++; await waiting; return fixture()(url, options) } })
  const pending = tasks.refresh()
  tasks.dispose()
  release()
  await pending
  await tasks.act('create', 'alpha', 'task')
  // Access is read before any sensitive list; disposal cancels that whole read window.
  expect(calls).toBe(1)
  expect(get(tasks)).toMatchObject({ access: null, instances: [], detail: null, receipt: null })
})

const existingMetadata = { session_id: 'existing-session', instance_id: 'alpha', name: '<script>existing</script>',
  project_id: 'existing-project', status: 'idle', online: true, updated_at: 1700000000 }

function metadataFixture(mode: 'read_only' | 'control', paths: string[], changed: () => boolean = () => false): Fetcher {
  return async (url, init) => {
    const path = String(url); paths.push(path)
    expect(init?.method ?? 'GET').toBe('GET')
    if (path === '/web/api/access') return json({ data: { mode, task_access: false, scopes: [],
      context: (changed() ? 'b' : 'a').repeat(64) } })
    if (path === '/web/api/instances?limit=100') return json({ data: [{ instance_id: 'alpha' }] })
    if (path === '/web/api/sessions?limit=100') return json({ data: [existingMetadata] })
    throw Error('Metadata-only readers must not request task content or operation history')
  }
}

test.each(['read_only', 'control'] as const)('%s metadata readers retain existing sessions without reading task content', async (mode) => {
  const paths: string[] = [], tasks = createTasks({ fetcher: metadataFixture(mode, paths) })
  try {
    await tasks.refresh()
    expect(get(tasks)).toMatchObject({ access: { mode, task_access: false }, sessions: [existingMetadata],
      catalog: null, selectedSession: '', detail: null, turns: null, events: null, operations: null })
    expect(paths.sort()).toEqual(['/web/api/access', '/web/api/access',
      '/web/api/instances?limit=100', '/web/api/sessions?limit=100'].sort())
  } finally { tasks.dispose() }
})

test('a changed closing metadata identity cannot publish the earlier session window', async () => {
  const paths: string[] = []
  let accessCalls = 0
  const tasks = createTasks({ fetcher: metadataFixture('read_only', paths, () => ++accessCalls > 1) })
  try {
    await tasks.refresh()
    expect(get(tasks)).toMatchObject({ access: null, sessions: [], catalog: null, detail: null })
    expect(get(tasks).problem).not.toBe('')
  } finally { tasks.dispose() }
})

test('metadata read denial clears a previously visible session instead of retaining old rows', async () => {
  const paths: string[] = [], base = metadataFixture('read_only', paths)
  let denied = false
  const tasks = createTasks({ fetcher: (url, init) => denied && String(url).includes('/sessions?')
    ? Promise.resolve(json({}, 403)) : base(url, init) })
  try {
    await tasks.refresh()
    expect(get(tasks).sessions[0]?.session_id).toBe(existingMetadata.session_id)
    denied = true; await tasks.refresh()
    expect(get(tasks)).toMatchObject({ access: null, sessions: [], catalog: null, detail: null })
  } finally { tasks.dispose() }
})

function handoffFixture(override: (path: string, init?: RequestInit) => Response | Promise<Response> | undefined = () => undefined) {
  const sessions = [
    { ...detail, name: 'source', project_id: 'team space' },
    { ...detail, session_id: 'session-b', name: 'reviewer', project_id: 'team space', status: 'running', active_turn_id: 'active-b' },
    { ...detail, session_id: 'session-c', name: 'other source', project_id: 'team space' },
    { ...detail, session_id: 'session-d', instance_id: 'beta', project_id: 'team space' },
    { ...detail, session_id: 'session-e', project_id: 'team\nspace' },
    { ...detail, session_id: 'session-f', project_id: 'team space', status: 'closing' },
    { ...detail, session_id: 'session-g', project_id: 'team space', online: false },
    { ...detail, session_id: 'session-h', project_id: '' },
  ]
  const paths: string[] = [], catalog = sessions.map((row) => ({ ...row, updated_at: 1700000000, category: 'idle', latest_turn: null }))
  const tasks = createTasks({ fetcher: async (url, init) => {
    const path = String(url)
    paths.push(path)
    const result = override(path, init)
    if (result) return result
    expect(init?.method ?? 'GET').toBe('GET')
    if (path.includes('/task-sessions?')) return json({ data: catalog, next_cursor: '' })
    if (path.includes('/turns?')) return json({ data: [], next_cursor: '' })
    const session = sessions.find((row) => path === '/web/api/sessions/' + row.session_id)
    return session ? json({ data: session }) : fixture()(url, init)
  } })
  async function prepare(...ids: string[]) {
    await tasks.refresh()
    for (const id of ids) tasks.toggleBatch(id)
    await tasks.batchRead()
    paths.length = 0
    return get(tasks).batch!
  }
  return { tasks, prepare, paths, catalog, sessions }
}

test('handoff verifies a current same-project target, even while its own turn is active', async () => {
  const data = handoffFixture()
  try {
    const batch = await data.prepare('session-a', 'session-c')
    expect(batchReviewTargets(batch, get(data.tasks).catalog).map((row) => row.session_id)).toEqual(['session-a', 'session-b', 'session-c'])
    const target = await data.tasks.verifyBatchHandoff(batch, 'session-b')
    expect(target).toMatchObject({ session_id: 'session-b', instance_id: 'alpha', project_id: 'team space', active_turn_id: 'active-b' })
    expect(data.paths).toEqual(['/web/api/access', '/web/api/sessions/session-b', '/web/api/task-sessions?limit=20&state=all', '/web/api/access'])
    expect(get(data.tasks).batch).toBe(batch)
    expect(get(data.tasks)).toMatchObject({ selectedSession: '', pending: null, outcome: 'none' })
  } finally { data.tasks.dispose() }
})

test.each(['session-d', 'session-e', 'session-h'])('handoff rejects mixed workspace or absent project for %s before network requests', async (id) => {
  const data = handoffFixture()
  try {
    const batch = await data.prepare('session-a', id)
    expect(batchReviewTargets(batch, get(data.tasks).catalog)).toEqual([])
    expect(await data.tasks.verifyBatchHandoff(batch, 'session-b')).toBeNull()
    expect(data.paths).toEqual([])
  } finally { data.tasks.dispose() }
})

test.each(['session-a', 'session-b'])('handoff checks %s in the closing catalog with the same permission scopes', async (omitted) => {
  let narrowed = false
  const data = handoffFixture((path) => narrowed && path.includes('/task-sessions?')
    ? json({ data: data.catalog.filter((row) => row.session_id !== omitted), next_cursor: '' }) : undefined)
  try {
    const batch = await data.prepare('session-a')
    narrowed = true
    expect(await data.tasks.verifyBatchHandoff(batch, 'session-b')).toBeNull()
    expect(get(data.tasks).access?.context).toBe(access.context)
    expect(get(data.tasks).batch).toBe(omitted === 'session-a' ? null : batch)
  } finally { data.tasks.dispose() }
})

test.each([
  { session_id: 'session-c' }, { instance_id: 'beta' }, { project_id: 'team\nspace' },
  { online: false }, { controllable: false }, { frozen: true }, { status: 'closing' }, { status: 'closed' },
])('handoff rejects contradictory destination detail %j', async (change) => {
  const data = handoffFixture((path) => path === '/web/api/sessions/session-b'
    ? json({ data: { ...data.sessions[1], ...change } }) : undefined)
  try {
    const batch = await data.prepare('session-a')
    expect(await data.tasks.verifyBatchHandoff(batch, 'session-b')).toBeNull()
    expect(get(data.tasks).selectedSession).toBe('')
  } finally { data.tasks.dispose() }
})

test.each(['hidden', 'new catalog', 'new selection'])('handoff discards a late verification after %s', async (changed) => {
  let release: ((response: Response) => void) | undefined, verifying: AbortSignal | undefined
  const data = handoffFixture((path, init) => {
    if (path !== '/web/api/sessions/session-b') return
    verifying = init?.signal as AbortSignal
    return new Promise<Response>((resolve) => { release = resolve })
  })
  try {
    const batch = await data.prepare('session-a')
    const pending = data.tasks.verifyBatchHandoff(batch, 'session-b')
    await pause()
    expect(release).toBeDefined()
    if (changed === 'hidden') data.tasks.setActive(false)
    else if (changed === 'new catalog') await data.tasks.catalogSearch({ q: 'other', instance_id: '', state: 'all' })
    else data.tasks.toggleBatch('session-c')
    expect(verifying?.aborted).toBe(changed !== 'new selection')
    release!(json({ data: data.sessions[1] }))
    expect(await pending).toBeNull()
    expect(get(data.tasks)).toMatchObject({ batch: null, refreshing: false })
  } finally { release?.(json({}, 403)); data.tasks.dispose() }
})

test('handoff with authority revoked in the closing check exposes no destination', async () => {
  let checking = false, checks = 0
  const data = handoffFixture((path) => checking && path === '/web/api/access' && ++checks > 1
    ? json({ data: { ...access, scopes: access.scopes.slice(0, 2) } }) : undefined)
  try {
    const batch = await data.prepare('session-a')
    checking = true
    expect(await data.tasks.verifyBatchHandoff(batch, 'session-b')).toBeNull()
    expect(checks).toBe(2)
    expect(get(data.tasks)).toMatchObject({ access: null, batch: null, batchSelection: [] })
  } finally { data.tasks.dispose() }
})

function turnHandoffFixture(override: (path: string, init?: RequestInit) => Response | Promise<Response> | undefined = () => undefined) {
  const turn = { turn_id: 'fixed-turn', session_id: 'session-a', instance_id: 'alpha', state: 'failed',
    created_at: 1700000000, updated_at: 1700000001, prompt: 'exact source', prompt_truncated: false }
  const exact = '/web/api/sessions/session-a/turns?limit=1&turn_id=fixed-turn'
  const data = handoffFixture((path, init) => {
    const response = override(path, init)
    if (response) return response
    if (path === exact) return json({ data: [turn], next_cursor: '' })
    if (path === '/web/api/turns/fixed-turn') return json({ data: turn })
  })
  // The fixed source is outside this catalog's authorized display window.
  const sourceRow = data.catalog.shift()!
  async function openSource() {
    await data.tasks.refresh()
    await data.tasks.openTarget('session-a', 'fixed-turn')
    data.paths.length = 0
    const source = turnHandoffSource(get(data.tasks))
    expect(source).not.toBeNull()
    return source!
  }
  return { ...data, turn, exact, sourceRow, openSource }
}

test.each(['failed', 'running'])('handoff revalidates a fixed %s source outside catalog without refetching evidence', async (state) => {
  const data = turnHandoffFixture()
  try {
    data.turn.state = state
    const source = await data.openSource()
    expect(source).toEqual({ epoch: 0, context: access.context, session: 'session-a', instance: 'alpha', project: 'team space', turn: 'fixed-turn' })
    expect(Object.isFrozen(source)).toBeTrue()
    expect(turnHandoffTargets(source, get(data.tasks).catalog).map((row) => row.session_id)).toEqual(['session-b', 'session-c'])
    expect(await data.tasks.verifyTurnHandoff(source, 'session-b')).toMatchObject({ session_id: 'session-b', active_turn_id: 'active-b' })
    expect(data.paths).toEqual(['/web/api/access', '/web/api/sessions/session-b', '/web/api/sessions/session-a', data.exact,
      '/web/api/task-sessions?limit=20&state=all', '/web/api/access'])
    expect(turnHandoffMatches(get(data.tasks), source)).toBeTrue()
    expect(turnHandoffSource({ ...get(data.tasks), turnMode: 'live' })).toBeNull()
    expect(turnHandoffSource({ ...get(data.tasks), events: null })).toBeNull()
  } finally { data.tasks.dispose() }
})

test('the same source session can be explicitly chosen only when eligible in the current catalog', async () => {
  const data = turnHandoffFixture()
  try {
    data.catalog.unshift(data.sourceRow)
    const source = await data.openSource()
    expect(await data.tasks.verifyTurnHandoff(source, 'session-a')).toMatchObject({ session_id: 'session-a' })
    expect(data.paths.filter((path) => path === '/web/api/sessions/session-a')).toHaveLength(1)
  } finally { data.tasks.dispose() }
})

test.each(['project alias', 'source denied', 'missing turn', 'wrong turn', 'wrong instance', 'cursor'])('handoff rejects an exact source with %s', async (problem) => {
  let checking = false
  const data = turnHandoffFixture((path) => {
    if (!checking) return
    if (path === '/web/api/sessions/session-a' && problem === 'source denied') return json({}, 403)
    if (path === '/web/api/sessions/session-a' && problem === 'project alias') return json({ data: { ...data.sessions[0], project_id: 'team\nspace' } })
    if (path !== data.exact) return
    if (problem === 'missing turn') return json({ data: [], next_cursor: '' })
    if (problem === 'wrong turn') return json({ data: [{ ...data.turn, turn_id: 'new-turn' }], next_cursor: '' })
    if (problem === 'wrong instance') return json({ data: [{ ...data.turn, instance_id: 'beta' }], next_cursor: '' })
    if (problem === 'cursor') return json({ data: [data.turn], next_cursor: 'invented' })
  })
  try {
    const source = await data.openSource()
    checking = true
    expect(await data.tasks.verifyTurnHandoff(source, 'session-b')).toBeNull()
    expect(turnHandoffMatches(get(data.tasks), source)).toBeFalse()
    expect(data.paths.some((path) => path.includes('/events?'))).toBeFalse()
  } finally { data.tasks.dispose() }
})

test.each(['hidden', 'return live'])('handoff drops a delayed exact turn response after %s', async (reason) => {
  let checking = false, release: ((response: Response) => void) | undefined, verifying: AbortSignal | undefined
  const data = turnHandoffFixture((path, init) => {
    if (checking && path === data.exact) {
      verifying = init?.signal as AbortSignal
      return new Promise<Response>((resolve) => { release = resolve })
    }
  })
  try {
    const source = await data.openSource()
    checking = true
    const pending = data.tasks.verifyTurnHandoff(source, 'session-b')
    await pause()
    expect(release).toBeDefined()
    checking = false
    if (reason === 'hidden') data.tasks.setActive(false)
    else await data.tasks.returnToLive()
    expect(verifying?.aborted).toBeTrue()
    release!(json({ data: [data.turn], next_cursor: '' }))
    expect(await pending).toBeNull()
  } finally { release?.(json({}, 403)); data.tasks.dispose() }
})
