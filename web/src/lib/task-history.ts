import { displayText, ReadProblem } from './api'
import { boolean, boundedText, cursor, member, record, taskId, timestamp, TURN_STATES } from './task-values'
import type { Tasks } from './task-state'

export type Turn = { turn_id: string; session_id: string; instance_id: string; state: string;
  created_at: number; updated_at: number; prompt: string; prompt_truncated: boolean }
export type Turns = { data: Turn[]; next_cursor: string }
export type TurnStatus = Omit<Turn, 'prompt' | 'prompt_truncated'>

export function turnStatusRecord(value: unknown, session: string, id = ''): TurnStatus {
  const row = record(value)
  if (row.session_id !== session || (id && row.turn_id !== id)) throw new ReadProblem('invalid')
  return { turn_id: taskId(row.turn_id), session_id: taskId(row.session_id), instance_id: taskId(row.instance_id),
    state: member(row.state, TURN_STATES), created_at: timestamp(row.created_at), updated_at: timestamp(row.updated_at) }
}
export function turnRecord(value: unknown, session: string): Turn {
  const row = record(value)
  return { ...turnStatusRecord(row, session), prompt: boundedText(row.prompt), prompt_truncated: boolean(row.prompt_truncated) }
}
export function turnPage(value: unknown, session: string, before = ''): Turns {
  const row = record(value)
  if (!Array.isArray(row.data) || row.data.length > 20) throw new ReadProblem('invalid')
  const data = row.data.map((item) => turnRecord(item, session)), next = cursor(row.next_cursor, before)
  if ((next && !data.length) || new Set(data.map((turn) => turn.turn_id)).size !== data.length) throw new ReadProblem('invalid')
  for (let index = 1; index < data.length; index++) {
    if (data[index].created_at > data[index - 1].created_at) throw new ReadProblem('invalid')
  }
  return { data, next_cursor: next }
}

const dispatchStates = {
  all: TURN_STATES,
  active: ['queued', 'running', 'cancel_requested'],
  attention: ['cancelled', 'failed', 'interrupted', 'lost'],
  completed: ['completed'],
}
const DISPATCH_PAGE_SIZE = 20
export const DISPATCH_HISTORY_LIMIT = 32
export type DispatchQuery = { instance_id: string; state: keyof typeof dispatchStates }
export type DispatchEntry = TurnStatus & { project_id: string; name: string }
export type DispatchCancelTarget = Readonly<Pick<DispatchEntry, 'turn_id' | 'session_id' | 'instance_id' | 'created_at'>>
export type DispatchPage = { data: DispatchEntry[]; next_cursor: string; readAt: number }
type DispatchBoundary = Pick<DispatchEntry, 'created_at' | 'turn_id'>
export type DispatchPosition = { before: string; lower: DispatchBoundary | null; turnIds: string[] }

export const defaultDispatchQuery = (): DispatchQuery => ({ instance_id: '', state: 'all' })

export function cancellableDispatchTurn(snapshot: Tasks, target: DispatchCancelTarget): DispatchEntry | null {
  if (!snapshot.dispatchOpen || snapshot.busy || snapshot.pending || snapshot.outcome === 'unknown' ||
      !snapshot.access?.task_access || !snapshot.access.scopes.includes('agent.turns:cancel')) return null
  return snapshot.dispatch?.data.find((row) =>
    row.turn_id === target.turn_id && row.session_id === target.session_id && row.instance_id === target.instance_id &&
    row.created_at === target.created_at && ['queued', 'running'].includes(row.state)) ?? null
}

function dispatchFields(value: unknown, keys: string[]) {
  const row = record(value)
  if (Object.keys(row).length !== keys.length || keys.some((key) => !Object.hasOwn(row, key))) throw new ReadProblem('invalid')
  return row
}

export function dispatchQuery(value: unknown): DispatchQuery {
  const row = dispatchFields(value, ['state', 'instance_id'])
  return { state: member(row.state, Object.keys(dispatchStates)) as DispatchQuery['state'],
    instance_id: row.instance_id === '' ? '' : taskId(row.instance_id) }
}

export function dispatchPath(query: DispatchQuery, before: string): string {
  const valid = dispatchQuery(query), params = new URLSearchParams({ limit: String(DISPATCH_PAGE_SIZE), state: valid.state })
  if (valid.instance_id) params.set('instance_id', valid.instance_id)
  if (before) params.set('before', cursor(before))
  return `/dispatch-history?${params}`
}

function dispatchEntry(value: unknown, query: DispatchQuery): DispatchEntry {
  const row = dispatchFields(value, ['instance_id', 'session_id', 'turn_id', 'project_id', 'name', 'state', 'created_at', 'updated_at'])
  const turn = turnStatusRecord(row, taskId(row.session_id))
  if (turn.updated_at < turn.created_at || !dispatchStates[query.state].includes(turn.state) ||
      (query.instance_id && turn.instance_id !== query.instance_id)) throw new ReadProblem('invalid')
  return { ...turn, project_id: displayText(boundedText(row.project_id, 1024), ''),
    name: displayText(boundedText(row.name, 1024), '') }
}

function descendingDispatch(turn: DispatchBoundary, previous: DispatchBoundary): boolean {
  return turn.created_at < previous.created_at || (turn.created_at === previous.created_at && turn.turn_id < previous.turn_id)
}

export function dispatchPage(value: unknown, query: DispatchQuery, position: DispatchPosition,
  trail: DispatchPosition[]): Omit<DispatchPage, 'readAt'> {
  const row = dispatchFields(value, ['data', 'next_cursor']), next = cursor(row.next_cursor, position.before)
  if (!Array.isArray(row.data) || row.data.length > DISPATCH_PAGE_SIZE ||
      (next && (!row.data.length || trail.some((entry) => entry.before === next)))) throw new ReadProblem('invalid')
  const data = row.data.map((item) => dispatchEntry(item, query)), seen = new Set(trail.flatMap((entry) => entry.turnIds))
  let previous = position.lower
  for (const turn of data) {
    if (seen.has(turn.turn_id) || (previous && !descendingDispatch(turn, previous))) throw new ReadProblem('invalid')
    seen.add(turn.turn_id); previous = turn
  }
  return { data, next_cursor: next }
}
