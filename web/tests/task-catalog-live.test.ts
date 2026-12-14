import { expect, test } from 'bun:test'
import { get } from 'svelte/store'
import { createTasks } from '../src/lib/tasks'
import { defaultDispatchQuery, dispatchPage, type DispatchPosition } from '../src/lib/task-history'
import { projectConversation } from '../src/lib/conversation'
import { MAX_EVENT_BYTES } from '../src/lib/task-events'
import { access, detail, fixture, json, pause } from './task-fixture'

const entry = { ...detail, updated_at: 1700000000, latest_turn: null, category: 'idle' }
const first = { data: [entry], next_cursor: 'second_page' }
const second = { data: [{ ...entry, session_id: 'session-z' }], next_cursor: '' }
const query = { instance_id: '', state: 'all' as const, q: '' }
const catalog = (path: string) => path.startsWith('/web/api/task-sessions?')

test('server query and bounded page navigation retain selected task and have no writes', async () => {
  const calls: string[] = [], posts: string[] = []
  const tasks = createTasks({ fetcher: fixture((path, init) => {
    if (init?.method === 'POST') posts.push(path)
    if (!catalog(path)) return undefined
    calls.push(path)
    return json(path.includes('after=') ? second : first)
  }) })
  try {
    await tasks.refresh(); await tasks.open('session-a'); await tasks.catalogNavigate('next')
    expect(get(tasks)).toMatchObject({ catalogPage: 2, selectedSession: 'session-a', selectedTurn: 'turn-a' })
    expect(get(tasks).catalog?.data.map((row) => row.session_id)).toEqual(['session-z'])
    await tasks.sync()
    expect(calls.at(-1)).toContain('after=second_page')
    await tasks.catalogNavigate('previous')
    expect(get(tasks)).toMatchObject({ catalogPage: 1, selectedSession: 'session-a' })
    await tasks.catalogSearch({ ...query, q: '工程_%', instance_id: 'alpha' })
    const params = new URL(calls.at(-1)!, 'https://abr.test').searchParams
    expect(params.get('q')).toBe('工程_%'); expect(params.get('instance_id')).toBe('alpha')
    expect(params.has('after')).toBeFalse(); expect(posts).toEqual([])
  } finally { tasks.dispose() }
})

test('a failed catalog refresh clears old list; query errors cannot relabel old rows', async () => {
  let fail = false
  const tasks = createTasks({ fetcher: fixture((path) => catalog(path) ? json(fail ? {} : first, fail ? 503 : 200) : undefined) })
  try {
    await tasks.refresh()
    await tasks.catalogSearch({ ...query, q: 'x'.repeat(129) })
    expect(get(tasks).catalogQuery.q).toBe('')
    expect(get(tasks).problem).not.toBe('')
    fail = true; await tasks.catalogSearch({ ...query, q: 'changed' })
    expect(get(tasks).catalog).toBeNull(); expect(get(tasks).sessions).toEqual([])
    expect(get(tasks).catalogQuery.q).toBe('changed')
  } finally { tasks.dispose() }
})

test('identity change discards page cursors and search before issuing the new account query', async () => {
  let context = access.context
  const requests: string[] = []
  const tasks = createTasks({ fetcher: fixture((path) => {
    if (path === '/web/api/access') return json({ data: { ...access, context } })
    if (catalog(path)) { requests.push(path); return json(first) }
    return undefined
  }) })
  try {
    await tasks.refresh(); await tasks.catalogSearch({ ...query, q: 'private-search' })
    context = 'b'.repeat(64); await tasks.sync()
    expect(get(tasks)).toMatchObject({ catalogQuery: query, catalogAfter: '', catalogPage: 1, catalogTrail: [] })
    expect(requests.at(-1)).not.toContain('private-search')
  } finally { tasks.dispose() }
})

test('late page response after forget cannot restore list, query, or selection', async () => {
  let release: () => void = () => undefined, waiting = false
  const gate = new Promise<void>((resolve) => { release = resolve })
  const tasks = createTasks({ fetcher: fixture((path) => {
    if (!catalog(path)) return undefined
    return waiting ? gate.then(() => json(second)) : json(first)
  }) })
  try {
    await tasks.refresh(); waiting = true
    const next = tasks.catalogNavigate('next')
    await new Promise((resolve) => setTimeout(resolve, 5))
    tasks.forget(); release(); await next
    expect(get(tasks)).toMatchObject({ catalog: null, catalogQuery: query, catalogTrail: [], selectedSession: '' })
  } finally { release(); tasks.dispose() }
})

test('a rejected page cursor recovers from the first page on explicit refresh', async () => {
  const paths: string[] = []
  const tasks = createTasks({ fetcher: fixture((path) => {
    if (!catalog(path)) return undefined
    paths.push(path)
    return path.includes('after=') ? json({}, 400) : json(first)
  }) })
  try {
    await tasks.refresh(); await tasks.catalogSearch({ ...query, q: 'saved-search' })
    await tasks.catalogNavigate('next')
    expect(get(tasks)).toMatchObject({ access: null, catalog: null, catalogAfter: '', catalogPage: 1, catalogTrail: [] })
    expect(get(tasks).catalogQuery.q).toBe('saved-search')
    await tasks.refresh()
    expect(get(tasks).catalog?.data).toHaveLength(1)
    expect(paths.at(-1)).not.toContain('after=')
  } finally { tasks.dispose() }
})

test('long catalogs retain only 32 back cursors and can always restart from home', async () => {
  const tasks = createTasks({ fetcher: fixture((path) => {
    if (!catalog(path)) return undefined
    const after = new URL(path, 'https://abr.test').searchParams.get('after') ?? ''
    const index = after ? Number(after.slice(1)) : 0
    return json({ data: [{ ...entry, session_id: `session-${String(index).padStart(5, '0')}` }], next_cursor: `p${index + 1}` })
  }) })
  try {
    await tasks.refresh()
    for (let index = 0; index < 40; index++) await tasks.catalogNavigate('next')
    expect(get(tasks).catalogPage).toBe(41); expect(get(tasks).catalogTrail).toHaveLength(32)
    expect(get(tasks).sessions).toHaveLength(1)
    for (let index = 0; index < 32; index++) await tasks.catalogNavigate('previous')
    expect(get(tasks).catalogPage).toBe(9); expect(get(tasks).catalogTrail).toHaveLength(0)
    await tasks.catalogNavigate('first')
    expect(get(tasks)).toMatchObject({ catalogAfter: '', catalogPage: 1, catalogTrail: [] })
  } finally { tasks.dispose() }
})

test('a changed authority cursor clears search, selected detail and the draft privacy epoch', async () => {
  const tasks = createTasks({ fetcher: fixture((path) => catalog(path)
    ? path.includes('after=') ? json({}, 403) : json(first) : undefined) })
  try {
    await tasks.refresh(); await tasks.open('session-a'); await tasks.catalogSearch({ ...query, q: 'private' })
    const epoch = get(tasks).contextEpoch
    await tasks.catalogNavigate('next')
    expect(get(tasks)).toMatchObject({ catalog: null, catalogQuery: query, catalogAfter: '', selectedSession: '', detail: null })
    expect(get(tasks).contextEpoch).toBeGreaterThan(epoch)
  } finally { tasks.dispose() }
})

const dispatched = { instance_id: 'alpha', session_id: 'session-a', turn_id: 'dispatch-z', project_id: 'fixed', name: 'Inspect results',
  state: 'completed', created_at: 1700000000, updated_at: 1700000001 }
const dispatchRoute = (path: string) => path.startsWith('/web/api/dispatch-history?')
const paramsFor = (path: string) => new URL(path, 'https://abr.test').searchParams
const dispatchFirst = { data: [dispatched], next_cursor: 'older' }
const dispatchSecond = { data: [{ ...dispatched, turn_id: 'dispatch-a' }], next_cursor: '' }

test('dispatch history uses only scoped GET windows and refreshes selected content when returning', async () => {
  const calls: string[] = []
  let shown = 'alpha'
  const tasks = createTasks({ fetcher: fixture((path, init) => {
    calls.push(path)
    expect(init?.method ?? 'GET').toBe('GET'); expect(init?.body).toBeUndefined()
    if (path.includes('/instances?')) return json({ data: [{ instance_id: shown, online: true }] })
    if (dispatchRoute(path)) return json(paramsFor(path).has('before') ? dispatchSecond : dispatchFirst)
    return undefined
  }) })
  try {
    await tasks.refresh(); await tasks.open('session-a'); calls.length = 0
    const { contextEpoch, selectedSession, selectedTurn } = get(tasks)
    await tasks.setDispatchOpen(true)
    expect(get(tasks)).toMatchObject({ dispatchOpen: true, dispatchIndex: 1, selectedSession, selectedTurn, contextEpoch,
      detail: null, currentTurn: null, turns: null, events: null })
    expect(get(tasks).dispatch?.readAt).toBeGreaterThan(1700000000000)
    expect(calls).toEqual(['/web/api/access', '/web/api/dispatch-history?limit=20&state=all', '/web/api/instances?limit=100', '/web/api/access'])
    await tasks.dispatchSearch({ instance_id: 'alpha', state: 'completed' })
    await tasks.dispatchNavigate('older')
    expect(get(tasks).dispatch?.data.map((row) => row.turn_id)).toEqual(['dispatch-a'])
    expect(get(tasks)).toMatchObject({ dispatchIndex: 2, dispatchQuery: { instance_id: 'alpha', state: 'completed' } })
    shown = 'bravo'; await tasks.sync()
    expect(get(tasks).instances.map((row) => row.instance_id)).toEqual(['bravo'])
    expect([...paramsFor(calls.filter(dispatchRoute).at(-1)!)]).toEqual([
      ['limit', '20'], ['state', 'completed'], ['instance_id', 'alpha'], ['before', 'older'],
    ])
    await tasks.dispatchNavigate('newer')
    expect(get(tasks)).toMatchObject({ dispatchIndex: 1, dispatchTrail: [], dispatch: dispatchFirst })
    await tasks.loadEvents(); await tasks.turnHistory(); await tasks.open('session-a'); await tasks.catalogNavigate('first')
    expect(calls.some((path) => /\/sessions\/|\/turns\/|\/events\?|\/session-operations\?/.test(path))).toBeFalse()
    const closing = tasks.setDispatchOpen(false)
    expect(get(tasks)).toMatchObject({ detail: null, currentTurn: null, dispatchOpen: false, dispatch: null, selectedSession, selectedTurn })
    await closing; await tasks.openTarget(selectedSession, selectedTurn)
    expect(get(tasks)).toMatchObject({ currentTurn: { turn_id: selectedTurn, prompt: 'inspect' }, turnMode: 'fixed' })
  } finally { tasks.dispose() }
})

test('dispatch validates complete metadata, filters, cursor bounds and descending turn identity', () => {
  const query = defaultDispatchQuery(), position: DispatchPosition = { before: '', lower: null, turnIds: [] }
  expect(dispatchPage(dispatchFirst, query, position, [])).toEqual(dispatchFirst)
  for (const payload of [
    { ...dispatchFirst, actor: 'extra' }, { data: [], next_cursor: 'more' }, { ...dispatchFirst, next_cursor: 'x'.repeat(2049) },
    { data: [{ ...dispatched, prompt: 'private' }], next_cursor: '' }, { data: [{ ...dispatched, name: false }], next_cursor: '' },
    { data: [{ ...dispatched, updated_at: dispatched.created_at - 1 }], next_cursor: '' },
    { data: [dispatched, dispatched], next_cursor: '' }, { data: [...dispatchSecond.data, dispatched], next_cursor: '' },
    { data: Array.from({ length: 21 }, () => dispatched), next_cursor: '' },
  ]) expect(() => dispatchPage(payload, query, position, [])).toThrow()
  expect(() => dispatchPage(dispatchFirst, { ...query, state: 'active' }, position, [])).toThrow()
  expect(() => dispatchPage(dispatchFirst, { ...query, instance_id: 'bravo' }, position, [])).toThrow()
  const older = { ...position, before: 'older', lower: dispatched }
  expect(dispatchPage(dispatchSecond, query, older, [])).toEqual(dispatchSecond)
  expect(() => dispatchPage(dispatchFirst, query, { ...older, before: 'next' }, [])).toThrow()
  expect(() => dispatchPage(dispatchSecond, query, older, [{ ...position, turnIds: ['dispatch-a'] }])).toThrow()
  expect(() => dispatchPage({ ...dispatchSecond, next_cursor: 'loop' }, query, older, [{ ...position, before: 'loop' }])).toThrow()
})

test('dispatch navigation keeps a bounded trail and can return to the latest page', async () => {
  const tasks = createTasks({ fetcher: fixture((path) => {
    if (!dispatchRoute(path)) return undefined
    const before = paramsFor(path).get('before'), page = before ? Number(before.slice(1)) : 0
    return json({ data: [{ ...dispatched, turn_id: `row-${page}`, created_at: dispatched.created_at - page }], next_cursor: `p${page + 1}` })
  }) })
  try {
    await tasks.refresh(); await tasks.setDispatchOpen(true)
    for (let index = 0; index < 40; index++) await tasks.dispatchNavigate('older')
    expect(get(tasks)).toMatchObject({ dispatchIndex: 41, dispatch: { data: [{ turn_id: 'row-40' }] } })
    expect(get(tasks).dispatchTrail).toHaveLength(32)
    for (let index = 0; index < 32; index++) await tasks.dispatchNavigate('newer')
    expect(get(tasks)).toMatchObject({ dispatchIndex: 9, dispatchTrail: [], dispatch: { data: [{ turn_id: 'row-8' }] } })
    await tasks.dispatchNavigate('latest')
    expect(get(tasks)).toMatchObject({ dispatchIndex: 1, dispatchTrail: [], dispatch: { data: [{ turn_id: 'row-0' }] } })
  } finally { tasks.dispose() }
})

test('dispatch discards the page on changed login, scopes or scoped cursor authority', async () => {
  for (const change of ['before', 'closing', 'scope', 'cursor']) {
    let permission = access, attempt = false, dispatchReads = 0
    const tasks = createTasks({ fetcher: fixture((path) => {
      if (path === '/web/api/access') return json({ data: permission })
      if (!dispatchRoute(path)) return undefined
      dispatchReads++
      if (attempt && change === 'closing') permission = { ...access, context: 'b'.repeat(64) }
      if (attempt && change === 'scope') permission = { ...access, scopes: access.scopes.slice(0, 2) }
      if (attempt && change === 'cursor') return json({}, 403)
      return json(attempt ? dispatchSecond : dispatchFirst)
    }) })
    try {
      await tasks.refresh(); await tasks.setDispatchOpen(true)
      const { contextEpoch } = get(tasks)
      attempt = true
      if (change === 'before') permission = { ...access, context: 'b'.repeat(64) }
      await tasks.dispatchNavigate('older')
      expect(get(tasks)).toMatchObject({ dispatch: null, dispatchOpen: false, dispatchQuery: defaultDispatchQuery(), dispatchTrail: [], dispatchIndex: 1 })
      expect(get(tasks).contextEpoch).toBeGreaterThan(contextEpoch)
      expect(dispatchReads).toBe(change === 'before' ? 1 : 2)
    } finally { tasks.dispose() }
  }
})

test('dispatch errors and deadline remove stale data without modifying an unknown write', async () => {
  let mode = 'ok', writes = 0
  const tasks = createTasks({ timeoutMs: 25, fetcher: fixture((path, init) => {
    if (init?.method === 'POST') { writes++; return json({}, 503) }
    if (!dispatchRoute(path)) return undefined
    if (mode === 'invalid') return json({ ...dispatchFirst, prompt: 'private text' })
    if (mode === 'timeout') return new Promise<Response>((_resolve, reject) => {
      init!.signal!.addEventListener('abort', () => reject(init!.signal!.reason), { once: true })
    })
    return json(dispatchFirst)
  }) })
  try {
    await tasks.refresh(); await tasks.act('send', 'session-a', 'retain this request'); await tasks.refresh()
    const pending = get(tasks).pending
    expect(pending?.key).toBeTruthy(); expect(pending?.body).toContain('retain this request')
    await tasks.setDispatchOpen(true)
    for (const error of ['invalid', 'timeout']) {
      mode = error; await tasks.sync()
      expect(get(tasks)).toMatchObject({ dispatch: null, dispatchOpen: true, dispatchTrail: [], dispatchIndex: 1, outcome: 'unknown' })
      expect(get(tasks).problem).not.toBe(''); expect(get(tasks).pending).toBe(pending)
      mode = 'ok'; await tasks.dispatchRefresh()
      expect(get(tasks).dispatch).toMatchObject(dispatchFirst)
    }
    expect(writes).toBe(1)
  } finally { tasks.dispose() }
})

test('leaving or hiding dispatch aborts held reads and a late reply cannot restore them', async () => {
  for (const leave of ['close', 'hide', 'forget']) {
    let release: () => void = () => undefined, waiting = false, signal: AbortSignal | null | undefined
    const gate = new Promise<void>((resolve) => { release = resolve })
    const tasks = createTasks({ fetcher: fixture((path, init) => {
      if (!dispatchRoute(path)) return undefined
      signal = init?.signal; waiting = true
      return gate.then(() => json(dispatchFirst))
    }) })
    try {
      await tasks.refresh(); const opening = tasks.setDispatchOpen(true)
      for (let index = 0; !waiting && index < 10; index++) await pause(2)
      expect(waiting).toBeTrue()
      if (leave === 'close') await tasks.setDispatchOpen(false)
      else if (leave === 'hide') tasks.setActive(false)
      else tasks.forget()
      expect(signal?.aborted).toBeTrue(); release(); await opening
      expect(get(tasks)).toMatchObject({ dispatch: null, dispatchOpen: false, dispatchTrail: [], refreshing: false })
    } finally { release(); tasks.dispose() }
  }
})

function comparisonFixture(override: (path: string, init?: RequestInit) => Response | Promise<Response> | undefined = () => undefined) {
  const rows = Array.from({ length: 6 }, (_, index) => ({ ...dispatched, turn_id: `compare-${index}`,
    instance_id: index === 2 ? 'beta' : 'alpha', session_id: index === 2 ? 'session-b' : 'session-a',
    created_at: dispatched.created_at - index }))
  const calls: string[] = [], posts: string[] = []
  const tasks = createTasks({ fetcher: fixture((path, init) => {
    calls.push(path)
    if (init?.method === 'POST') posts.push(path)
    const response = override(path, init)
    if (response) return response
    if (dispatchRoute(path)) return paramsFor(path).has('before')
      ? json({ data: [{ ...dispatchSecond.data[0], created_at: dispatched.created_at - rows.length }], next_cursor: '' })
      : json({ data: rows, next_cursor: 'older' })
    const params = paramsFor(path), turn = rows.find((row) => row.turn_id === params.get('turn_id'))
    if (!turn) return
    if (path.includes('/turns?')) return json({ data: [{ ...turn, prompt: `instruction ${turn.turn_id}`, prompt_truncated: false }], next_cursor: '' })
    if (path.includes('/events?')) return json({ data: [replyEvent(turn, 1)], next_cursor: 1 })
  }) })
  async function open() { await tasks.refresh(); await tasks.setDispatchOpen(true); calls.length = 0 }
  return { tasks, calls, posts, rows, open }
}

function replyEvent(turn: typeof dispatched, position: number, text = `reply ${turn.turn_id}`) {
  return { session_id: turn.session_id, turn_id: turn.turn_id, cursor: position, event_id: `event-${turn.turn_id}-${position}`,
    kind: 'message.completed', payload: { text, item_id: 'same-provider-item' } }
}

test('comparison selects distinct exact turns within one page and reads nothing until requested', async () => {
  const data = comparisonFixture((path) => path === '/web/api/access'
    ? json({ data: { ...access, scopes: access.scopes.slice(0, 2) } }) : undefined)
  try {
    await data.open()
    data.rows.forEach(({ turn_id }) => data.tasks.toggleDispatchTurn(turn_id))
    data.tasks.toggleDispatchTurn('not-listed')
    expect(data.calls).toEqual([])
    expect(get(data.tasks).dispatchSelection).toEqual(data.rows.slice(0, 5).map((row) => row.turn_id))
    await data.tasks.compareDispatchTurns()
    const compare = get(data.tasks).dispatchCompare!
    expect(compare.rows[0].entry.session_id).toBe(compare.rows[1].entry.session_id)
    expect(compare.rows.map(({ record }) => projectConversation(record.events.data).messages[0].text))
      .toEqual(data.rows.slice(0, 5).map((row) => `reply ${row.turn_id}`))
    const turnReads = data.calls.filter((path) => path.includes('/turns?'))
    expect(turnReads).toEqual(data.rows.slice(0, 5).map(({ session_id, turn_id }) =>
      `/web/api/sessions/${session_id}/turns?limit=1&turn_id=${turn_id}`))
    expect(data.calls.filter((path) => path.includes('/events?'))).toHaveLength(5)
    expect(data.calls[0]).toBe('/web/api/access')
    expect(dispatchRoute(data.calls.at(-2)!)).toBeTrue()
    expect(data.calls.at(-1)).toBe('/web/api/access')
    data.calls.length = 0
    data.rows[0].updated_at++
    await data.tasks.sync(); await data.tasks.dispatchRefresh()
    expect(get(data.tasks).dispatch?.data[0].updated_at).toBe(data.rows[0].updated_at)
    expect(get(data.tasks).dispatchCompare).toBe(compare)
    expect(data.calls.some((path) => /\/turns\?|\/events\?/.test(path))).toBeFalse()
    await data.tasks.dispatchNavigate('older')
    expect(get(data.tasks)).toMatchObject({ dispatchSelection: [], dispatchCompare: null, dispatchIndex: 2 })
    expect(data.posts).toEqual([])
  } finally { data.tasks.dispose() }
})

test('five busy comparisons share two event pages per turn and one total byte budget', async () => {
  const data = comparisonFixture((path) => {
    if (!path.includes('/events?')) return
    const params = paramsFor(path), after = Number(params.get('after'))
    const turn = data.rows.find((row) => row.turn_id === params.get('turn_id'))!
    const rows = Array.from({ length: 50 }, (_, index) => replyEvent(turn, after + index + 1, '字'.repeat(3000)))
    return json({ data: rows, next_cursor: rows.at(-1)!.cursor })
  })
  try {
    await data.open()
    data.rows.slice(0, 5).forEach(({ turn_id }) => data.tasks.toggleDispatchTurn(turn_id))
    await data.tasks.compareDispatchTurns()
    const rows = get(data.tasks).dispatchCompare!.rows
    const bytes = rows.flatMap(({ record }) => record.events.data)
      .reduce((total, event) => total + new TextEncoder().encode(JSON.stringify(event)).length, 0)
    expect(bytes).toBeLessThanOrEqual(MAX_EVENT_BYTES)
    expect(rows.every(({ record }) => record.more && record.trimmed && record.events.next_cursor === 100)).toBeTrue()
    expect(data.calls.filter((path) => path.includes('/events?'))).toHaveLength(10)
  } finally { data.tasks.dispose() }
})

test.each(['turn ID', 'instance', 'session', 'creation time', 'cursor'] as const)('comparison rejects wrong exact turn %s', async (change) => {
  const data = comparisonFixture((path) => {
    if (!path.includes('/turns?')) return
    const expected = data.rows[0]
    const changes = { 'turn ID': { turn_id: 'other' }, instance: { instance_id: 'beta' }, session: { session_id: 'session-b' },
      'creation time': { created_at: expected.created_at - 1 }, cursor: {} }
    const turn = { ...expected, ...changes[change], prompt: 'faked expected', prompt_truncated: false }
    return json({ data: [turn], next_cursor: change === 'cursor' ? 'unexpected' : '' })
  })
  try {
    await data.open(); data.tasks.toggleDispatchTurn('compare-0')
    await data.tasks.compareDispatchTurns()
    expect(get(data.tasks)).toMatchObject({ dispatchSelection: [], dispatchCompare: null })
    expect(get(data.tasks).problem).toContain('校验')
    expect(data.calls.some((path) => path.includes('/events?'))).toBeFalse()
  } finally { data.tasks.dispose() }
})

test.each(['closing', 'poll'])('comparison clears when the authorized dispatch window narrows during %s', async (when) => {
  let narrowed = false
  const data = comparisonFixture((path) => narrowed && dispatchRoute(path)
    ? json({ data: data.rows.filter((row) => row.instance_id === 'alpha'), next_cursor: '' }) : undefined)
  try {
    await data.open(); data.tasks.toggleDispatchTurn('compare-0'); data.tasks.toggleDispatchTurn('compare-2')
    if (when === 'poll') await data.tasks.compareDispatchTurns()
    narrowed = true
    await (when === 'poll' ? data.tasks.sync() : data.tasks.compareDispatchTurns())
    expect(get(data.tasks)).toMatchObject({ dispatchSelection: [], dispatchCompare: null, access: { context: access.context } })
    expect(get(data.tasks).problem).toContain('请重新选择')
  } finally { data.tasks.dispose() }
})

test.each(['hide', 'clear', 'filter'])('comparison aborts owned reads and drops late replies on %s', async (when) => {
  let release: ((response: Response) => void) | undefined, signal: AbortSignal | undefined
  const data = comparisonFixture((path, init) => {
    if (!path.includes('/events?')) return
    signal = init?.signal as AbortSignal
    return new Promise<Response>((resolve) => { release = resolve })
  })
  try {
    await data.open(); data.tasks.toggleDispatchTurn('compare-0')
    const pending = data.tasks.compareDispatchTurns()
    for (let index = 0; !release && index < 10; index++) await pause(2)
    expect(release).toBeDefined()
    if (when === 'hide') data.tasks.setActive(false)
    else if (when === 'clear') data.tasks.clearDispatchComparison()
    else await data.tasks.dispatchSearch({ state: 'completed', instance_id: '' })
    expect(signal?.aborted).toBeTrue()
    expect(get(data.tasks)).toMatchObject({ dispatchSelection: [], dispatchCompare: null, refreshing: false })
    if (when === 'clear') data.tasks.toggleDispatchTurn('compare-1')
    release!(json({ data: [replyEvent(data.rows[0], 1)], next_cursor: 1 }))
    await pending
    expect(get(data.tasks).dispatchCompare).toBeNull()
    expect(get(data.tasks).dispatchSelection).toEqual(when === 'clear' ? ['compare-1'] : [])
  } finally { release?.(json({ data: [], next_cursor: 0 })); data.tasks.dispose() }
})

test('failed comparison preserves the original pending unknown submission without running another write', async () => {
  const data = comparisonFixture((path, init) => {
    if (init?.method === 'POST') return json({}, 503)
    if (path.includes('/events?')) return json({}, 500)
  })
  try {
    await data.tasks.refresh(); await data.tasks.act('send', 'session-a', 'keep exact pending command')
    const pending = get(data.tasks).pending
    await data.open(); data.tasks.toggleDispatchTurn('compare-0')
    await data.tasks.compareDispatchTurns()
    expect(get(data.tasks)).toMatchObject({ dispatchSelection: [], dispatchCompare: null, outcome: 'unknown' })
    expect(get(data.tasks).pending).toBe(pending)
    expect(data.posts).toHaveLength(1)
  } finally { data.tasks.dispose() }
})

test('comparison never accepts reply events from another round of the same session', async () => {
  const data = comparisonFixture((path) => path.includes('/events?')
    ? json({ data: [replyEvent(data.rows[1], 1)], next_cursor: 1 }) : undefined)
  try {
    await data.open(); data.tasks.toggleDispatchTurn('compare-0')
    await data.tasks.compareDispatchTurns()
    expect(get(data.tasks)).toMatchObject({ dispatchSelection: [], dispatchCompare: null })
    expect(get(data.tasks).problem).toContain('校验')
  } finally { data.tasks.dispose() }
})

test('authorization changes after the exact comparison reads discard every reply', async () => {
  let armed = false, checks = 0
  const data = comparisonFixture((path) => armed && path === '/web/api/access' && ++checks > 1
    ? json({ data: { ...access, context: 'b'.repeat(64) } }) : undefined)
  try {
    await data.open(); data.tasks.toggleDispatchTurn('compare-0')
    armed = true
    await data.tasks.compareDispatchTurns()
    expect(data.calls.some((path) => path.includes('/events?'))).toBeTrue()
    expect(get(data.tasks)).toMatchObject({ access: null, dispatch: null, dispatchSelection: [], dispatchCompare: null })
  } finally { data.tasks.dispose() }
})

test.each(['closing grant', 'released sync', 'legacy'])('cancel observation protects the instance scope on %s', async (when) => {
  const target = { ...dispatched, state: 'running' }, status = `/web/api/turns/${target.turn_id}`
  let scope = 'a'.repeat(64), posts = 0
  const reads: string[] = []
  const tasks = createTasks({ fetcher: fixture((path, init) => {
    if (init?.method === 'POST') { posts++; return json({}, 503) }
    reads.push(path)
    if (path === '/web/api/access') return json({ data: { ...access, ...(when === 'legacy' ? {} : { instance_scope: scope }) } })
    if (dispatchRoute(path)) return json({ data: [target], next_cursor: '' })
    if (path === status) return json({ data: { ...target, state: 'cancelled' } })
    if (path === '/web/api/sessions/session-a' && when === 'closing grant') scope = 'b'.repeat(64)
  }) })
  try {
    await tasks.refresh(); await tasks.setDispatchOpen(true); await tasks.cancelDispatchTurn(target)
    const { pending, contextEpoch } = get(tasks)
    reads.length = 0
    await tasks.checkDispatchCancel()
    if (when === 'legacy') {
      expect(reads).toEqual(['/web/api/access', '/web/api/access'])
      expect(get(tasks).pending).toBe(pending)
      expect(get(tasks)).toMatchObject({ cancelCheck: null, outcome: 'unknown', dispatchOpen: true })
    } else if (when === 'released sync') {
      expect(get(tasks).cancelCheck?.released).toBeTrue()
      scope = 'b'.repeat(64); await tasks.sync()
      expect(get(tasks)).toMatchObject({ cancelCheck: null, pending: null, outcome: 'none', dispatchOpen: true })
    } else {
      expect(get(tasks)).toMatchObject({ cancelCheck: null, outcome: 'unknown', dispatchOpen: true })
      expect(get(tasks).pending).toBe(pending)
    }
    expect(reads.filter((path) => path === status)).toHaveLength(when === 'legacy' ? 0 : 1)
    expect(get(tasks)).toMatchObject({ contextEpoch, receipt: null })
    expect(posts).toBe(1)
  } finally { tasks.dispose() }
})
