import { expect, test } from 'bun:test'
import { get } from 'svelte/store'
import { createTasks } from '../src/lib/tasks'
import { eventPage, turnPage } from '../src/lib/task-models'
import { appendEvents, MAX_EVENT_BYTES, type Events } from '../src/lib/task-events'
import { ReadProblem } from '../src/lib/api'
import { turnStatusRecord } from '../src/lib/task-history'
import { access, event, eventPages, fixture, json, pause, turn } from './task-fixture'

test('separately valid event pages cannot reuse a retained event identity', () => {
  const first = eventPage({ data: [event(1, 'first private reply')], next_cursor: 1 }, 'session-a', 0, 'turn-a')
  const reused = { ...event(2, 'different text under the same event ID'), event_id: 'event-1' }
  const next = eventPage({ data: [reused], next_cursor: 2 }, 'session-a', 1, 'turn-a')
  const saved = JSON.stringify(first)
  expect(() => appendEvents(first, next)).toThrow(ReadProblem)
  expect(JSON.stringify(first)).toBe(saved)
})

test('event continuation rejects non-progress, inconsistent and unordered cursors', () => {
  const first = eventPage({ data: [event(2)], next_cursor: 2 }, 'session-a', 0, 'turn-a')
  const after = eventPage({ data: [event(3)], next_cursor: 3 }, 'session-a', 2, 'turn-a').data[0]!
  for (const next of [
    { data: [after], next_cursor: 2 }, { data: [after], next_cursor: 4 },
    { data: [{ ...after, cursor: 2 }], next_cursor: 2 },
    { data: [{ ...after, cursor: 1 }], next_cursor: 1 },
    { data: [after, { ...after, cursor: 4 }], next_cursor: 4 },
    { data: [{ ...after, cursor: 4 }, { ...after, event_id: 'other' }], next_cursor: 3 },
    { data: [], next_cursor: 1 }, { data: [], next_cursor: 3 },
  ]) expect(() => appendEvents(first, next)).toThrow(ReadProblem)
  expect(appendEvents(first, { data: [], next_cursor: 2 })).toEqual({ events: first, trimmed: false })
})

test('an event reused at the eviction boundary is rejected before history is trimmed', () => {
  let previous: Events | null = null
  for (let after = 0; after < 500; after += 50) {
    const data = Array.from({ length: 50 }, (_, offset) => event(after + offset + 1))
    previous = appendEvents(previous, eventPage({ data, next_cursor: after + 50 }, 'session-a', after)).events
  }
  const repeated = { ...event(501), event_id: 'event-1' }
  const next = eventPage({ data: [repeated], next_cursor: 501 }, 'session-a', 500)
  expect(() => appendEvents(previous, next)).toThrow(ReadProblem)
  const valid = eventPage({ data: [event(501)], next_cursor: 501 }, 'session-a', 500)
  const advanced = appendEvents(previous, valid)
  expect(advanced.trimmed).toBeTrue()
  expect(advanced.events.data).toHaveLength(500)
  expect(advanced.events.data[0]?.cursor).toBe(2)
  expect(advanced.events.next_cursor).toBe(501)
})

test('a duplicate event from the next polling read clears private facts and stops without replaying an unknown write', async () => {
  let corrupt = false, posts = 0, reads = 0
  const tasks = createTasks({ pollIntervalMs: 10, fetcher: fixture((path, init) => {
    if (init?.method === 'POST') { posts++; return Promise.reject(new Error('lost acknowledgement')) }
    if (!path.includes('/events?')) return undefined
    reads++
    const after = Number(new URL(path, 'https://abr.test').searchParams.get('after'))
    const data = after === 0 ? [event(1, 'private accepted event')]
      : corrupt ? [{ ...event(2, 'must never be published'), event_id: 'event-1' }] : []
    return json({ data, next_cursor: data.at(-1)?.cursor ?? after })
  }) })
  try {
    await tasks.refresh(); await tasks.open('session-a')
    await tasks.act('send', 'session-a', 'retain original private intent')
    const pending = get(tasks).pending
    await tasks.sync(); expect(get(tasks).events?.data[0]?.text).toBe('private accepted event')
    corrupt = true; await tasks.sync()
    expect(get(tasks)).toMatchObject({ access: null, detail: null, currentTurn: null, events: null,
      turns: null, readAt: null, syncStopped: true, outcome: 'unknown' })
    expect(get(tasks).pending).toBe(pending)
    expect(pending?.body).toContain('retain original private intent')
    const stopped = reads; tasks.setActive(true); await pause(30)
    await tasks.act('send', 'session-a', 'must not replay or replace')
    expect(reads).toBe(stopped); expect(posts).toBe(1)
  } finally { tasks.dispose() }
})

test('event paging appends three bounded pages and explicitly reports trimmed history', async () => {
  const tasks = createTasks({ fetcher: fixture(eventPages(700)) })
  try {
    await tasks.refresh(); await tasks.open('session-a')
    expect(get(tasks).events?.data.length).toBe(150)
    expect(get(tasks).eventsMore).toBeTrue()
    await tasks.loadEvents(); await tasks.loadEvents(); await tasks.loadEvents()
    expect(get(tasks).events?.data.length).toBe(500)
    expect(get(tasks).events?.data[0].cursor).toBe(101)
    expect(get(tasks).eventsTrimmed).toBeTrue()
    await tasks.loadEvents()
    expect(get(tasks).events?.next_cursor).toBe(700)
    expect(get(tasks).eventsMore).toBeFalse()
  } finally { tasks.dispose() }
})

test('event memory is bounded by bytes as well as event count', async () => {
  const tasks = createTasks({ fetcher: fixture(eventPages(100, 'x'.repeat(16384))) })
  try {
    await tasks.refresh(); await tasks.open('session-a')
    const state = get(tasks)
    expect(state.eventsTrimmed).toBeTrue()
    expect(state.events?.next_cursor).toBe(100)
    const bytes = state.events!.data.reduce((sum, value) => sum + new TextEncoder().encode(JSON.stringify(value)).length, 0)
    expect(bytes).toBeLessThanOrEqual(MAX_EVENT_BYTES)
  } finally { tasks.dispose() }
})

test('confirmed create request opens actual returned session using only GET followups', async () => {
  let posts = 0
  const queued = { request_id: 'request-a', instance_id: 'alpha', session_id: '', status: 'queued' }
  const tasks = createTasks({ fetcher: fixture((path, init) => {
    if (init?.method === 'POST') { posts++; return json({ data: queued }, 202) }
    if (path === '/web/api/session-requests/request-a') return json({ data: { ...queued, session_id: 'session-a', status: 'created' } })
    return undefined
  }) })
  try {
    await tasks.refresh(); await tasks.act('create', 'alpha', 'new task')
    expect(get(tasks)).toMatchObject({ selectedSession: 'session-a', selectedTurn: 'turn-a', tracking: null, outcome: 'accepted' })
    expect(get(tasks).detail?.session_id).toBe('session-a')
    expect(posts).toBe(1)
  } finally { tasks.dispose() }
})

test('read window cannot publish a mixture of two login contexts', async () => {
  let calls = 0
  const tasks = createTasks({ fetcher: fixture((path) => path === '/web/api/access'
    ? json({ data: { ...access, context: ++calls === 1 ? access.context : 'b'.repeat(64) } }) : undefined) })
  try {
    await tasks.refresh()
    expect(get(tasks)).toMatchObject({ access: null, instances: [], sessions: [], detail: null, syncStopped: true })
    expect(get(tasks).contextEpoch).toBeGreaterThan(0)
  } finally { tasks.dispose() }
})

test('turn history is session bound, bounded, sorted, and preserves the original prompt', () => {
  expect(turnPage({ data: [turn], next_cursor: '' }, 'session-a').data[0].prompt).toBe('inspect')
  expect(() => turnPage({ data: [turn], next_cursor: '' }, 'other')).toThrow()
  expect(() => turnPage({ data: [{ ...turn, prompt: '字'.repeat(6000) }], next_cursor: '' }, 'session-a')).toThrow()
  expect(() => turnPage({ data: [turn, { ...turn, turn_id: 'new', created_at: turn.created_at + 1 }], next_cursor: '' }, 'session-a')).toThrow()
  expect(() => turnPage({ data: [turn], next_cursor: 'same' }, 'session-a', 'same')).toThrow()
})

test('event metadata preserves safe item identity and rejects another turn or invalid chunks', () => {
  const row = event(1), payload = { ...row.payload, item_id: 'opaque-item', exit_code: 1, paths: ['src/main.py'] }
  const parsed = eventPage({ data: [{ ...row, payload }], next_cursor: 1 }, 'session-a', 0, 'turn-a')
  expect(parsed.data[0]).toMatchObject({ item_id: 'opaque-item', chunk_index: 0, chunk_count: 1, exit_code: 1, paths: ['src/main.py'] })
  expect(eventPage({ data: [{ ...row, payload: { ...payload, item_id: 'message/1' } }], next_cursor: 1 }, 'session-a', 0).data[0].item_id).toBe('message/1')
  expect(() => eventPage({ data: [row], next_cursor: 1 }, 'session-a', 0, 'other')).toThrow()
  expect(() => eventPage({ data: [{ ...row, payload: { ...payload, chunk_index: 1 } }], next_cursor: 1 }, 'session-a', 0)).toThrow()
})

test('selected turn status cannot substitute a different turn, session or invalid state', () => {
  expect(turnStatusRecord(turn, 'session-a', 'turn-a').state).toBe('completed')
  expect(() => turnStatusRecord({ ...turn, turn_id: 'other' }, 'session-a', 'turn-a')).toThrow()
  expect(() => turnStatusRecord(turn, 'other', 'turn-a')).toThrow()
  expect(() => turnStatusRecord({ ...turn, state: 'claimed-success' }, 'session-a', 'turn-a')).toThrow()
})
