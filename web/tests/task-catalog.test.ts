import { expect, test } from 'bun:test'
import { get } from 'svelte/store'
import { catalogPage, catalogQuery, catalogPath } from '../src/lib/task-catalog'
import { cancellableDispatchTurn } from '../src/lib/task-history'
import { accessRecord } from '../src/lib/task-models'
import { createTasks } from '../src/lib/tasks'
import { access, detail, fixture, json, pause } from './task-fixture'

const query = { instance_id: '', state: 'all', q: '' } as const
const entry = { session_id: 'session-a', instance_id: 'alpha', name: 'task', project_id: 'fixed',
  online: true, status: 'idle', updated_at: 1700000000, category: 'attention',
  latest_turn: { turn_id: 'turn-a', state: 'failed', created_at: 1700000000, updated_at: 1700000001 } }

test('catalog keeps idle session availability separate from latest failed outcome', () => {
  const page = catalogPage({ data: [entry], next_cursor: '' }, query)
  expect(page.data[0]).toMatchObject({ status: 'idle', category: 'attention', latest_turn: { state: 'failed' } })
  expect(catalogPage({ data: [{ ...entry, latest_turn: null, category: 'idle' }], next_cursor: '' }, query).data[0].latest_turn).toBeNull()
})

test('catalog rejects duplicate, unordered, cross-instance, wrong-filter and non-progress pages', () => {
  const bad = [
    { data: [entry, entry], next_cursor: '' },
    { data: [{ ...entry, session_id: 'z' }, entry], next_cursor: '' },
    { data: [], next_cursor: 'cursor' },
    { data: [{ ...entry, latest_turn: { ...entry.latest_turn, updated_at: 0 } }], next_cursor: '' },
    { data: [{ ...entry, category: 'success' }], next_cursor: '' },
    { data: [{ ...entry, online: 'true' }], next_cursor: '' },
  ]
  for (const value of bad) expect(() => catalogPage(value, query)).toThrow()
  expect(() => catalogPage({ data: [entry], next_cursor: '' }, { ...query, instance_id: 'other' })).toThrow()
  expect(() => catalogPage({ data: [entry], next_cursor: '' }, { ...query, state: 'completed' })).toThrow()
  expect(() => catalogPage({ data: [entry], next_cursor: 'cursor' }, query, 'cursor')).toThrow()
  expect(() => catalogPage({ data: Array.from({ length: 21 }, () => entry), next_cursor: '' }, query)).toThrow()
})

test('catalog query is bounded and encoded; no arbitrary query fields reach the request', () => {
  const normalized = catalogQuery({ ...query, q: '  项目_% & next  ', ignored: 'private' })
  expect(normalized).toEqual({ ...query, q: '项目_% & next' })
  const url = new URL(catalogPath(normalized), 'https://abr.test')
  expect(url.pathname).toBe('/task-sessions')
  expect(url.searchParams.get('q')).toBe('项目_% & next')
  expect(url.searchParams.get('limit')).toBe('20')
  for (const change of [{ state: 'unknown' }, { instance_id: '../alpha' }, { q: 'x'.repeat(129) }, { q: 'a\nb' }]) {
    expect(() => catalogQuery({ ...query, ...change })).toThrow()
  }
})

const history = { instance_id: 'alpha', state: 'history', q: '' } as const
const base = { session_id: 'session-a', instance_id: 'alpha', name: 'recorded task', project_id: 'project',
  online: false, status: 'idle', updated_at: 1700000000, category: 'attention',
  latest_turn: { turn_id: 'turn-a', state: 'failed', created_at: 1700000000, updated_at: 1700000001 } }

test('history query preserves instance filter and requests server-side historical selection', () => {
  expect(catalogQuery(history)).toEqual(history)
  const request = new URL(catalogPath(history), 'https://abr.test')
  expect(request.searchParams.get('instance_id')).toBe('alpha')
  expect(request.searchParams.get('state')).toBe('history')
})

test('history accepts failures cancellation and closed sessions without claiming execution authority', () => {
  for (const state of ['failed', 'cancelled', 'interrupted', 'lost', 'completed']) {
    const row = { ...base, category: state === 'completed' ? 'completed' : 'attention', latest_turn: { ...base.latest_turn, state } }
    expect(catalogPage({ data: [row], next_cursor: '' }, history).data[0].latest_turn?.state).toBe(state)
  }
  expect(catalogPage({ data: [{ ...base, status: 'closed', category: 'closed', latest_turn: null }], next_cursor: '' }, history).data).toHaveLength(1)
  for (const row of [{ ...base, category: 'active' }, { ...base, status: 'uncertain', latest_turn: null },
      { ...base, category: 'idle', latest_turn: null }, { ...base, instance_id: 'unauthorized' }]) {
    expect(() => catalogPage({ data: [row], next_cursor: '' }, history)).toThrow()
  }
})


test('instance handoff rejects stale or duplicate directory identities and malformed requests', async () => {
  const { instanceTaskQuery } = await import('../src/lib/task-catalog')
  const instance = { instance_id: 'alpha', name: '', project_id: '', online: false, last_seen: null }
  expect(instanceTaskQuery({ sequence: 1, instanceId: 'alpha' }, [instance])).toEqual({ instance_id: 'alpha', state: 'all', q: '' })
  for (const request of [{ sequence: 0, instanceId: 'alpha' }, { sequence: NaN, instanceId: 'alpha' },
      { sequence: 1, instanceId: '../alpha' }, { sequence: 2, instanceId: 'foreign' }]) {
    expect(() => instanceTaskQuery(request, [instance])).toThrow()
  }
  expect(() => instanceTaskQuery({ sequence: 1, instanceId: 'alpha' }, [])).toThrow()
  expect(() => instanceTaskQuery({ sequence: 1, instanceId: 'alpha' }, [instance, instance])).toThrow()
})

const directoryPath = (path: string) => path.startsWith('/web/api/task-sessions?') && path.includes('instance_id=')
const dispatchPath = (path: string) => path.startsWith('/web/api/dispatch-history?')
const params = (path: string) => new URL(path, 'https://abr.test').searchParams

function exactReviewFixture(override: (path: string, init?: RequestInit) => Response | Promise<Response> | undefined = () => undefined) {
  const source = { ...detail, project_id: 'shared project' }
  const second = { ...source, session_id: 'session-b' }
  const reviewer = { ...source, session_id: 'idle-reviewer', name: 'Quiet reviewer' }
  const directory = [{ ...reviewer, category: 'idle', latest_turn: null, updated_at: 1700000000 },
    { ...reviewer, session_id: 'reviewer-alias', project_id: 'shared\nproject', category: 'idle', latest_turn: null, updated_at: 1700000000 }]
  const rows = ['round-b', 'round-a'].map((turn_id, index) => ({ turn_id, session_id: source.session_id, instance_id: 'alpha',
    project_id: 'same display label', name: 'Source', state: 'completed', created_at: 1700000000 - index, updated_at: 1700000001 }))
  const requests: string[] = [], posts: string[] = []
  const tasks = createTasks({ fetcher: fixture((path, init) => {
    requests.push(path)
    if (init?.method === 'POST') posts.push(path)
    const result = override(path, init)
    if (result) return result
    if (dispatchPath(path)) return json({ data: rows, next_cursor: '' })
    if (directoryPath(path)) return json({ data: directory, next_cursor: 'more' })
    if (path === '/web/api/sessions/session-a') return json({ data: source })
    if (path === '/web/api/sessions/session-b') return json({ data: second })
    if (path === '/web/api/sessions/idle-reviewer') return json({ data: reviewer })
    const turn = rows.find((row) => row.turn_id === params(path).get('turn_id'))
    if (path.includes('/turns?') && turn) return json({ data: [{ ...turn, prompt: 'separate instruction', prompt_truncated: false }], next_cursor: '' })
    if (path.includes('/events?') && turn) return json({ data: [{ session_id: turn.session_id, turn_id: turn.turn_id,
      event_id: `event-${turn.turn_id}`, cursor: 1, kind: 'message.completed', payload: { text: `reply ${turn.turn_id}` } }], next_cursor: 1 })
  }) })
  async function compare() {
    await tasks.refresh(); await tasks.setDispatchOpen(true)
    rows.forEach(({ turn_id }) => tasks.toggleDispatchTurn(turn_id))
    await tasks.compareDispatchTurns()
    const compare = get(tasks).dispatchCompare
    expect(compare?.rows).toHaveLength(2)
    requests.length = 0
    return compare!
  }
  return { tasks, requests, posts, rows, reviewer, source, second, directory, compare }
}

test('dispatch review discovers idle targets from exact source workspace and verifies same-session distinct turns', async () => {
  const data = exactReviewFixture()
  try {
    const source = await data.compare()
    await data.tasks.prepareDispatchReview(source, 'Quiet reviewer')
    const review = get(data.tasks).dispatchReview!
    expect(review.source).toBe(source)
    expect(review).toMatchObject({ query: 'Quiet reviewer', hasMore: true, targets: [{ session_id: 'idle-reviewer', latest_turn: null }] })
    expect(data.requests.filter(directoryPath)).toEqual(['/web/api/task-sessions?limit=20&state=all&instance_id=alpha&q=Quiet+reviewer'])
    expect(data.requests.filter((path) => path === '/web/api/sessions/session-a')).toHaveLength(1)
    expect(data.requests.some((path) => /\/turns\?|\/events\?/.test(path))).toBeFalse()
    data.requests.length = 0
    await data.tasks.sync()
    expect(data.requests.some(directoryPath)).toBeFalse()
    expect(get(data.tasks).dispatchReview).toBe(review)
    data.requests.length = 0
    expect(await data.tasks.verifyDispatchReview(review, 'idle-reviewer')).toMatchObject({ session_id: 'idle-reviewer', project_binding: 'shared project' })
    expect(data.requests.filter((path) => path.includes('/turns?'))).toEqual(data.rows.map((row) =>
      `/web/api/sessions/session-a/turns?limit=1&turn_id=${row.turn_id}`))
    expect(data.requests.filter((path) => path === '/web/api/sessions/session-a')).toHaveLength(1)
    expect(data.requests.at(0)).toBe('/web/api/access')
    expect(data.requests.at(-1)).toBe('/web/api/access')
    expect(data.requests.some((path) => path.includes('/events?'))).toBeFalse()
    expect(data.posts).toEqual([])
    expect(get(data.tasks).dispatchCompare).toBe(source)
    expect(get(data.tasks).dispatchReview).toBe(review)
  } finally { data.tasks.dispose() }
})

test.each(['instances', 'project alias', 'blank project'])('dispatch review keeps the comparison with an explanation for mixed %s', async (kind) => {
  const data = exactReviewFixture()
  try {
    data.rows[1].session_id = 'session-b'
    if (kind === 'instances') data.rows[1].instance_id = 'beta'
    else data.second.project_id = kind === 'project alias' ? 'shared\nproject' : ''
    const source = await data.compare()
    await data.tasks.prepareDispatchReview(source)
    expect(get(data.tasks).dispatchCompare).toBe(source)
    expect(get(data.tasks).dispatchReview).toMatchObject({ source, targets: [], hasMore: false })
    expect(get(data.tasks).dispatchReview?.reason).toContain('同一项目和实例')
    expect(data.requests.some(directoryPath)).toBeFalse()
    expect(data.posts).toEqual([])
  } finally { data.tasks.dispose() }
})

test.each(['prepare', 'confirm'])('dispatch review clears if closing metadata loses a source during %s', async (when) => {
  let narrowed = false
  const data = exactReviewFixture((path) => narrowed && dispatchPath(path)
    ? json({ data: data.rows.slice(0, 1), next_cursor: '' }) : undefined)
  try {
    const source = await data.compare()
    if (when === 'prepare') {
      narrowed = true
      await data.tasks.prepareDispatchReview(source)
    } else {
      await data.tasks.prepareDispatchReview(source)
      const review = get(data.tasks).dispatchReview!
      narrowed = true
      expect(await data.tasks.verifyDispatchReview(review, 'idle-reviewer')).toBeNull()
    }
    expect(get(data.tasks)).toMatchObject({ dispatchSelection: [], dispatchCompare: null, dispatchReview: null })
    expect(data.posts).toEqual([])
  } finally { data.tasks.dispose() }
})

test.each(['foreign project', 'closed target', 'uncontrollable', 'removed target', 'wrong turn'])('dispatch review rejects %s at confirmation', async (kind) => {
  let confirming = false
  const data = exactReviewFixture((path) => {
    if (!confirming) return
    if (kind === 'removed target' && directoryPath(path)) return json({ data: [], next_cursor: '' })
    if (kind === 'wrong turn' && path.includes('/turns?')) return json({ data: [{ ...data.rows[0], created_at: 1,
      prompt: 'changed', prompt_truncated: false }], next_cursor: '' })
    if (path === '/web/api/sessions/idle-reviewer') {
      const change = kind === 'foreign project' ? { project_id: 'shared\nproject' } :
        kind === 'closed target' ? { status: 'closing' } : { controllable: false }
      return json({ data: { ...data.reviewer, ...change } })
    }
  })
  try {
    const source = await data.compare()
    await data.tasks.prepareDispatchReview(source)
    const review = get(data.tasks).dispatchReview!
    data.requests.length = 0
    confirming = true
    expect(await data.tasks.verifyDispatchReview(review, 'idle-reviewer')).toBeNull()
    expect(data.requests.some((path) => path.includes('/events?'))).toBeFalse()
    expect(data.posts).toEqual([])
  } finally { data.tasks.dispose() }
})

test.each(['hide', 'filter', 'different selection'])('dispatch review directory never returns after %s', async (change) => {
  let resume: ((value: Response) => void) | undefined, signal: AbortSignal | undefined
  const data = exactReviewFixture((path, init) => {
    if (!directoryPath(path)) return
    signal = init?.signal as AbortSignal
    return new Promise<Response>((resolve) => { resume = resolve })
  })
  try {
    const source = await data.compare()
    const pending = data.tasks.prepareDispatchReview(source)
    for (let index = 0; !resume && index < 10; index++) await pause(2)
    expect(resume).toBeDefined()
    if (change === 'hide') data.tasks.setActive(false)
    else if (change === 'filter') await data.tasks.dispatchSearch({ state: 'completed', instance_id: '' })
    else data.tasks.toggleDispatchTurn('round-a')
    expect(signal?.aborted).toBeTrue()
    resume!(json({ data: data.directory, next_cursor: '' })); await pending
    expect(get(data.tasks)).toMatchObject({ dispatchCompare: null, dispatchReview: null, refreshing: false })
  } finally { resume?.(json({ data: [], next_cursor: '' })); data.tasks.dispose() }
})

test('dispatch review preserves an unknown pending command and permits no confirmation or replay', async () => {
  const data = exactReviewFixture((path, init) => init?.method === 'POST' ? json({}, 503) :
    path === '/web/api/access' ? json({ data: access }) : undefined)
  try {
    await data.tasks.refresh()
    await data.tasks.act('send', 'session-a', 'original command')
    const pending = get(data.tasks).pending
    expect(pending?.key).toBeTruthy()
    const source = await data.compare()
    await data.tasks.prepareDispatchReview(source)
    const review = get(data.tasks).dispatchReview!
    data.requests.length = 0
    expect(await data.tasks.verifyDispatchReview(review, 'idle-reviewer')).toBeNull()
    expect(get(data.tasks).pending).toBe(pending)
    expect(data.requests).toEqual([])
    expect(data.posts).toHaveLength(1)
  } finally { data.tasks.dispose() }
})

function dispatchCancelFixture(reply: (request: RequestInit, count: number) => Response | Promise<Response>,
  options: { permission?: string[]; read?: (path: string, init?: RequestInit) => Response | Promise<Response> | undefined } = {}) {
  const active = { session_id: 'session-a', instance_id: 'alpha', turn_id: 'exact-target',
    name: 'work', project_id: 'fixed', state: 'running', created_at: 1700000000, updated_at: 1700000001 }
  const sameSession = { ...active, turn_id: 'other-turn', state: 'queued', created_at: 1700000002, updated_at: 1700000002 }
  const posts: { path: string; init: RequestInit }[] = []
  const reads: string[] = []
  const tasks = createTasks({ fetcher: fixture((path, init) => {
    if (init?.method === 'POST') {
      posts.push({ path, init })
      return reply(init, posts.length)
    }
    reads.push(path)
    const supplied = options.read?.(path, init)
    if (supplied) return supplied
    if (path === '/web/api/access') return json({ data: { ...access, instance_scope: 'a'.repeat(64),
      scopes: options.permission ?? ['agent.instances:read', 'agent.sessions:read', 'agent.turns:cancel'] } })
    if (dispatchPath(path)) return params(path).has('before')
      ? json({ data: [active], next_cursor: '' }) : json({ data: [sameSession], next_cursor: 'next' })
  }) })
  async function open() {
    await tasks.refresh(); await tasks.setDispatchOpen(true)
    await tasks.dispatchSearch({ instance_id: 'alpha', state: 'active' })
    await tasks.dispatchNavigate('older')
  }
  return { tasks, active, sameSession, posts, reads, open }
}

test.each(['cancelled', 'cancel_requested'])('dispatch cancellation with cancel-only scope accepts one exact %s receipt', async (status) => {
  const data = dispatchCancelFixture(() => json({ data: { ...data.active, state: status } }, 202))
  try {
    if (status === 'cancelled') data.active.state = 'queued'
    await data.open()
    const snapshot = get(data.tasks), original = { ...data.active }
    expect(snapshot.access?.scopes).not.toContain('agent.sessions:write')
    expect(cancellableDispatchTurn(snapshot, original)?.turn_id).toBe(original.turn_id)
    await data.tasks.cancelDispatchTurn(original)
    expect(data.posts).toHaveLength(1)
    expect(data.posts[0]).toMatchObject({ path: '/web/api/turns/exact-target/cancel', init: {
      method: 'POST', body: '{}', headers: { 'X-ABR-Context': access.context } } })
    expect(get(data.tasks)).toMatchObject({ dispatchOpen: true, dispatchIndex: 2, outcome: 'accepted', pending: null,
      receipt: { id: original.turn_id, session_id: original.session_id, status, kind: 'cancel' } })
    expect(get(data.tasks).dispatch?.data[0].state).toBe(original.state)
  } finally { data.tasks.dispose() }
})

test('dispatch cancellation does not follow a departed row or accept a different session, instance or creation time', async () => {
  const data = dispatchCancelFixture(() => json({}, 500))
  try {
    await data.open()
    const current = { ...data.active }
    for (const wrong of [data.sameSession, { ...current, session_id: 'session-b' },
      { ...current, instance_id: 'beta' }, { ...current, created_at: current.created_at - 1 }]) {
      expect(cancellableDispatchTurn(get(data.tasks), wrong)).toBeNull()
      await data.tasks.cancelDispatchTurn(wrong)
    }
    await data.tasks.dispatchNavigate('latest')
    await data.tasks.cancelDispatchTurn(current)
    await data.tasks.setDispatchOpen(false)
    await data.tasks.cancelDispatchTurn(data.sameSession)
    expect(data.posts).toEqual([])
  } finally { data.tasks.dispose() }
})

test.each(['cancel_requested', 'completed', 'failed', 'cancelled'])('dispatch cancel rejects an existing %s row', async (status) => {
  const data = dispatchCancelFixture(() => json({}, 500))
  try {
    await data.open()
    data.sameSession.state = status
    await data.tasks.dispatchSearch({ instance_id: '', state: 'all' })
    expect(get(data.tasks).dispatch?.data[0].state).toBe(status)
    await data.tasks.cancelDispatchTurn(data.sameSession)
    expect(data.posts).toEqual([])
  } finally { data.tasks.dispose() }
})

test('read-only or send-only access cannot cancel from dispatch', async () => {
  const data = dispatchCancelFixture(() => json({}, 500), { permission: access.scopes.filter((scope) => scope !== 'agent.turns:cancel') })
  try {
    await data.open()
    expect(get(data.tasks).access?.scopes).toContain('agent.sessions:write')
    expect(cancellableDispatchTurn(get(data.tasks), data.active)).toBeNull()
    await data.tasks.cancelDispatchTurn(data.active)
    expect(data.posts).toEqual([])
  } finally { data.tasks.dispose() }
})

test('known cancellation conflict preserves open dispatch query, page and identity while clearing stale metadata', async () => {
  const data = dispatchCancelFixture(() => json({}, 409))
  try {
    await data.open()
    const { dispatchPosition, dispatchTrail, dispatchQuery, contextEpoch, catalog } = get(data.tasks)
    await data.tasks.cancelDispatchTurn(data.active)
    expect(get(data.tasks)).toMatchObject({ dispatchOpen: true, dispatchIndex: 2, dispatch: null, dispatchCompare: null,
      dispatchReview: null, dispatchSelection: [], outcome: 'rejected', pending: null, contextEpoch })
    expect(get(data.tasks).dispatchPosition).toBe(dispatchPosition)
    expect(get(data.tasks).dispatchTrail).toBe(dispatchTrail)
    expect(get(data.tasks).dispatchQuery).toBe(dispatchQuery)
    expect(get(data.tasks).catalog).toBe(catalog)
    expect(data.posts).toHaveLength(1)
  } finally { data.tasks.dispose() }
})

test.each(['session', 'instance', 'timestamp', 'turn', 'state', 'network'] as const)('bad %s cancel receipt preserves exact original retry', async (kind) => {
  const data = dispatchCancelFixture((_init, count) => {
    if (count === 1 && kind === 'network') return json({}, 503)
    const incorrect = { session: { session_id: 'wrong' }, instance: { instance_id: 'beta' }, timestamp: { created_at: 1 },
      turn: { turn_id: 'different-turn' }, state: { state: 'running' }, network: {} }
    return json({ data: { ...data.active, state: 'cancel_requested', ...(count === 1 ? incorrect[kind] : {}) } }, 202)
  })
  try {
    await data.open()
    const expected = { ...data.active }, epoch = get(data.tasks).contextEpoch
    await data.tasks.cancelDispatchTurn(expected)
    const pending = get(data.tasks).pending
    expect(pending).toMatchObject({ kind: 'cancel', target: 'exact-target', body: '{}',
      dispatchCancel: { turn_id: expected.turn_id, instance_id: expected.instance_id, session_id: expected.session_id,
        created_at: expected.created_at } })
    expect(Object.isFrozen(pending?.dispatchCancel)).toBeTrue()
    expect(get(data.tasks)).toMatchObject({ outcome: 'unknown', dispatchOpen: true, dispatch: null, dispatchIndex: 2, contextEpoch: epoch })
    await data.tasks.sync()
    await data.tasks.cancelDispatchTurn(expected)
    expect(data.posts).toHaveLength(1)
    expect(get(data.tasks).pending).toBe(pending)
    await data.tasks.retry()
    expect(data.posts).toHaveLength(2)
    expect(data.posts[0].path).toBe(data.posts[1].path)
    expect(data.posts[1].init.headers).toEqual(data.posts[0].init.headers)
    expect(data.posts[1].init.body).toBe(data.posts[0].init.body)
    expect(get(data.tasks)).toMatchObject({ outcome: 'accepted', pending: null, receipt: { status: 'cancel_requested' } })
  } finally { data.tasks.dispose() }
})

test('cancel scope loss uses existing identity cleanup and never replays the request', async () => {
  const data = dispatchCancelFixture(() => json({}, 403))
  try {
    await data.open()
    const epoch = get(data.tasks).contextEpoch
    await data.tasks.cancelDispatchTurn(data.active)
    expect(get(data.tasks)).toMatchObject({ dispatchOpen: false, dispatch: null, pending: null, access: null })
    expect(get(data.tasks).contextEpoch).toBeGreaterThan(epoch)
    await data.tasks.retry()
    expect(data.posts).toHaveLength(1)
  } finally { data.tasks.dispose() }
})

const cancellationStatusPath = '/web/api/turns/exact-target'
test('instance scope is optional and only a lowercase SHA-256 digest under exact task access', () => {
  expect(accessRecord(access).instance_scope).toBeUndefined()
  expect(accessRecord({ ...access, instance_scope: 'a'.repeat(64) }).instance_scope).toBe('a'.repeat(64))
  for (const instance_scope of [null, undefined, 'A'.repeat(64), 'a'.repeat(63), 1])
    expect(() => accessRecord({ ...access, instance_scope })).toThrow()
  expect(() => accessRecord({ ...access, task_access: false, scopes: [], instance_scope: 'a'.repeat(64) })).toThrow()
})
test.each(['completed', 'failed', 'interrupted', 'cancelled', 'queued', 'running', 'cancel_requested', 'lost'])(
  'read-only cancellation check shows %s and only releases on a certain terminal result', async (state) => {
    const data = dispatchCancelFixture(() => json({}, 503), { read: (path) => path === cancellationStatusPath
      ? json({ data: { ...data.active, state, actor: 'never retain', idempotency_key: 'never retain' } }) : undefined })
    try {
      await data.open(); await data.tasks.cancelDispatchTurn(data.active)
      const pending = get(data.tasks).pending, page = get(data.tasks).dispatchPosition
      const released = ['completed', 'failed', 'interrupted', 'cancelled'].includes(state)
      data.reads.length = 0
      await data.tasks.checkDispatchCancel()
      expect(data.reads).toEqual(['/web/api/access', cancellationStatusPath, '/web/api/sessions/session-a', '/web/api/access'])
      expect(data.posts).toHaveLength(1)
      const snapshot = get(data.tasks)
      expect(snapshot).toMatchObject({ outcome: released ? 'none' : 'unknown', receipt: null, dispatchOpen: true,
        dispatchIndex: 2, cancelCheck: { turn: { turn_id: data.active.turn_id, state }, released } })
      expect(snapshot.dispatchPosition).toBe(page)
      expect(snapshot.pending).toBe(released ? null : pending)
      expect(JSON.stringify(snapshot.cancelCheck)).not.toContain('never retain')
    } finally { data.tasks.dispose() }
  },
)

test.each(['404', 'binding', 'time'])('failed exact %s check clears the old observation but keeps the command and view', async (kind) => {
  let fresh = true
  const data = dispatchCancelFixture(() => json({}, 503), { read: (path) => {
    if (path !== cancellationStatusPath) return
    if (!fresh && kind === '404') return json({}, 404)
    return json({ data: { ...data.active, state: fresh ? 'running' : 'cancelled',
      instance_id: !fresh && kind === 'binding' ? 'beta' : 'alpha',
      updated_at: data.active.updated_at + (fresh ? 1 : 0) } })
  } })
  try {
    await data.open(); await data.tasks.cancelDispatchTurn(data.active)
    const pending = get(data.tasks).pending, position = get(data.tasks).dispatchPosition
    await data.tasks.checkDispatchCancel()
    expect(get(data.tasks).cancelCheck?.turn.state).toBe('running')
    fresh = false; await data.tasks.checkDispatchCancel()
    expect(get(data.tasks)).toMatchObject({ dispatchOpen: true, dispatchIndex: 2, cancelCheck: null, outcome: 'unknown', receipt: null })
    expect(get(data.tasks).dispatchPosition).toBe(position)
    expect(get(data.tasks).pending).toBe(pending)
    expect(data.posts).toHaveLength(1)
  } finally { data.tasks.dispose() }
})

test.each(['opening context', 'closing context', 'closing grant'])('exact cancel check fails closed on changed %s', async (change) => {
  let checking = false, accessReads = 0
  const data = dispatchCancelFixture(() => json({}, 503), { read: (path) => {
    if (!checking) return
    if (path === '/web/api/access' && change !== 'closing grant' && ++accessReads >= (change === 'opening context' ? 1 : 2))
      return json({ data: { ...access, context: 'b'.repeat(64), instance_scope: 'a'.repeat(64),
        scopes: ['agent.instances:read', 'agent.sessions:read', 'agent.turns:cancel'] } })
    if (path === cancellationStatusPath) return json({ data: { ...data.active, state: 'cancelled' } })
    if (path === '/web/api/sessions/session-a' && change === 'closing grant') return json({}, 403)
  } })
  try {
    await data.open(); await data.tasks.cancelDispatchTurn(data.active)
    const epoch = get(data.tasks).contextEpoch
    checking = true; data.reads.length = 0
    await data.tasks.checkDispatchCancel()
    expect(get(data.tasks)).toMatchObject({ outcome: 'unknown', cancelCheck: null, pending: null, receipt: null, dispatchOpen: false })
    expect(get(data.tasks).contextEpoch).toBeGreaterThan(epoch)
    expect(data.reads.includes(cancellationStatusPath)).toBe(change !== 'opening context')
    expect(data.posts).toHaveLength(1)
  } finally { data.tasks.dispose() }
})

test('an exact cancel check works outside dispatch but cannot publish after hiding', async () => {
  let release: ((response: Response) => void) | undefined, signal: AbortSignal | undefined
  const data = dispatchCancelFixture(() => json({}, 503), { read: (path, init) => {
    if (path !== cancellationStatusPath) return
    signal = init?.signal as AbortSignal
    return new Promise<Response>((resolve) => { release = resolve })
  } })
  try {
    await data.open(); await data.tasks.cancelDispatchTurn(data.active); await data.tasks.setDispatchOpen(false)
    const original = get(data.tasks).pending, reading = data.tasks.checkDispatchCancel()
    for (let index = 0; !release && index < 10; index++) await pause(2)
    expect(release).toBeDefined()
    expect(get(data.tasks).busy).toBeTrue()
    await data.tasks.retry(); await data.tasks.checkDispatchCancel()
    expect(data.reads.filter((path) => path === cancellationStatusPath)).toHaveLength(1)
    data.tasks.setActive(false)
    expect(signal?.aborted).toBeTrue()
    release!(json({ data: { ...data.active, state: 'cancelled' } })); await reading
    expect(get(data.tasks)).toMatchObject({ cancelCheck: null, receipt: null, outcome: 'unknown', dispatchOpen: false, refreshing: false })
    expect(get(data.tasks).pending).toBe(original)
    expect(data.posts).toHaveLength(1)
  } finally { release?.(json({}, 404)); data.tasks.dispose() }
})
