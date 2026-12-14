import { ReadProblem } from './api'
import type { CatalogEntry, CatalogPage } from './task-catalog'
import { appendEvents, eventPage, MAX_EVENT_BYTES, type Events } from './task-events'
import type { DispatchEntry, DispatchPage } from './task-history'
import { detailRecord, record, taskId, type Turn } from './task-models'
import { resultContext } from './task-results'
import type { Execute, Patch, StatePort, Tasks, Work } from './task-state'
import type { ReadTask } from './task-selection'
import { checkedTurnPage, exactTurnPath, latestTurnPath, turnBoundary, type TurnBoundary, type TurnPosition } from './turn-query'
import { cursor } from './task-values'

export type RecapRow = { turn: Turn; events: Events; more: boolean; trimmed: boolean }
export type RecapPage = { rows: RecapRow[]; next_cursor: string; readAt: number }
export type RecapDirection = 'latest' | 'older' | 'newer' | 'refresh'
export type BatchRow = { session: CatalogEntry; latest: RecapRow | null }
export type BatchPage = { rows: BatchRow[]; readAt: number }
export type DispatchCompare = { rows: { entry: DispatchEntry; record: RecapRow }[]; readAt: number }
export type DispatchReviewWorkspace = { instance: string; project: string }
export type DispatchReview = { source: DispatchCompare; targets: CatalogEntry[]; query: string; hasMore: boolean;
  reason?: string; workspace?: DispatchReviewWorkspace }
export type TurnHandoffSource = Readonly<{ epoch: number; context: string; session: string; instance: string; project: string; turn: string }>
export const RECAP_TURNS = 5
export const BATCH_TASKS = 5
const ROW_BYTES = Math.floor(MAX_EVENT_BYTES / RECAP_TURNS)
export const recapReset = () => ({ recap: null as RecapPage | null, recapCursor: '', recapLower: null as TurnBoundary | null,
  recapTrail: [] as TurnPosition[], recapPage: 1 })
export const batchReset = () => ({ batchSelection: [] as string[], batch: null as BatchPage | null })

async function readRow(read: ReadTask, turn: Turn, signal: AbortSignal, maxBytes = ROW_BYTES): Promise<RecapRow> {
  const path = `/sessions/${encodeURIComponent(turn.session_id)}/events?limit=50&turn_id=${encodeURIComponent(turn.turn_id)}`
  const first = eventPage(await read(`${path}&after=0`, signal), turn.session_id, 0, turn.turn_id)
  const head = appendEvents(null, first, maxBytes)
  if (first.data.length < 50) return { turn, ...head, more: false }
  const next = eventPage(await read(`${path}&after=${first.next_cursor}`, signal), turn.session_id, first.next_cursor, turn.turn_id)
  const ids = new Set(first.data.map((event) => event.event_id))
  if (next.data.some((event) => ids.has(event.event_id))) throw new ReadProblem('invalid')
  const tail = appendEvents(head.events, next, maxBytes)
  return { turn, events: tail.events, more: next.data.length === 50, trimmed: head.trimmed || tail.trimmed }
}

export function batchTargets(ids: string[], catalog: CatalogPage | null): CatalogEntry[] {
  if (!catalog || ids.length > BATCH_TASKS || new Set(ids).size !== ids.length) return []
  const targets: CatalogEntry[] = []
  for (const id of ids) {
    const row = catalog.data.find((entry) => entry.session_id === id)
    if (!row) return []
    targets.push(row)
  }
  return targets
}

export function batchTargetsMatch(targets: CatalogEntry[], catalog: CatalogPage): boolean {
  return targets.every((target) => catalog.data.some((row) =>
    row.session_id === target.session_id && row.instance_id === target.instance_id &&
    row.project_binding === target.project_binding))
}

export function batchReviewTargets(batch: BatchPage | null, catalog: CatalogPage | null): CatalogEntry[] {
  if (!catalog || !batch?.rows.length || batch.rows.length > BATCH_TASKS) return []
  const sources = batch.rows.map(({ session }) => session)
  const { instance_id, project_binding } = sources[0]
  if (!project_binding || !batchTargetsMatch(sources, catalog) ||
      !sources.every((source) => source.instance_id === instance_id && source.project_binding === project_binding)) return []
  return handoffTargets(instance_id, project_binding, catalog)
}

export function handoffTargets(instance: string, project: string, catalog: CatalogPage): CatalogEntry[] {
  return catalog.data.filter((row) => row.instance_id === instance && row.project_binding === project &&
    row.online === true && row.category !== 'closed' && !['closed', 'closing'].includes(row.status))
}

function selectedTurnBinding(snapshot: Tasks): TurnHandoffSource | null {
  if (snapshot.turnMode !== 'fixed' || snapshot.readAt === null || snapshot.syncStopped || !snapshot.access?.context) return null
  const result = resultContext(snapshot)
  if (!result || !result.detail.project_binding) return null
  return { epoch: snapshot.contextEpoch, context: snapshot.access.context, session: result.detail.session_id,
    instance: result.detail.instance_id, project: result.detail.project_binding, turn: result.turn.turn_id }
}

export function turnHandoffSource(snapshot: Tasks): TurnHandoffSource | null {
  if (snapshot.busy || snapshot.refreshing) return null
  const source = selectedTurnBinding(snapshot)
  return source ? Object.freeze(source) : null
}

export function turnHandoffMatches(snapshot: Tasks, source: TurnHandoffSource): boolean {
  const current = selectedTurnBinding(snapshot)
  return !!current && current.epoch === source.epoch && current.context === source.context &&
    current.session === source.session && current.instance === source.instance && current.project === source.project &&
    current.turn === source.turn
}

export function turnHandoffTargets(source: TurnHandoffSource | null, catalog: CatalogPage | null): CatalogEntry[] {
  return source && catalog ? handoffTargets(source.instance, source.project, catalog) : []
}

export async function readBatchRows(read: ReadTask, targets: CatalogEntry[], signal: AbortSignal): Promise<BatchRow[]> {
  return Promise.all(targets.map(async (session) => {
    const raw = await read(latestTurnPath(session.session_id), signal)
    const page = checkedTurnPage(raw, session.session_id, session.instance_id)
    if (page.data.length > 1) throw new ReadProblem('invalid')
    const latest = page.data[0] ? await readRow(read, page.data[0], signal, Math.floor(MAX_EVENT_BYTES / BATCH_TASKS)) : null
    return { session, latest }
  }))
}

export function dispatchTargets(ids: string[], page: DispatchPage | null): DispatchEntry[] {
  if (!page || ids.length > BATCH_TASKS || new Set(ids).size !== ids.length) return []
  const targets: DispatchEntry[] = []
  for (const id of ids) {
    const row = page.data.find((entry) => entry.turn_id === id)
    if (!row) return []
    targets.push(row)
  }
  return targets
}

export function dispatchTargetsMatch(targets: DispatchEntry[], page: DispatchPage): boolean {
  return targets.every((target) => page.data.some((row) => row.turn_id === target.turn_id &&
    row.session_id === target.session_id && row.instance_id === target.instance_id && row.created_at === target.created_at))
}

export function dispatchReviewEntries(state: Tasks, source: DispatchCompare): DispatchEntry[] {
  if (!state.dispatchOpen || state.dispatchCompare !== source || !state.dispatch) return []
  const selected = dispatchTargets(state.dispatchSelection, state.dispatch)
  const entries = source.rows.map(({ entry }) => entry)
  if (entries.length !== selected.length || entries.some((entry, index) => entry.turn_id !== selected[index].turn_id) ||
      !dispatchTargetsMatch(entries, state.dispatch)) return []
  return entries
}

export async function readDispatchTurn(read: ReadTask, entry: DispatchEntry, signal: AbortSignal): Promise<Turn> {
  const raw = await read(exactTurnPath(entry.session_id, entry.turn_id), signal)
  const page = checkedTurnPage(raw, entry.session_id, entry.instance_id)
  const turn = page.data[0]
  if (page.next_cursor || page.data.length !== 1 || turn.turn_id !== entry.turn_id || turn.created_at !== entry.created_at) {
    throw new ReadProblem('invalid')
  }
  return turn
}

export async function readDispatchRows(read: ReadTask, entries: DispatchEntry[], signal: AbortSignal): Promise<DispatchCompare['rows']> {
  return Promise.all(entries.map(async (entry) => {
    const turn = await readDispatchTurn(read, entry, signal)
    const record = await readRow(read, turn, signal, Math.floor(MAX_EVENT_BYTES / BATCH_TASKS))
    return { entry, record }
  }))
}

export function createRecapReader(port: StatePort, read: ReadTask) {
  return async (signal: AbortSignal): Promise<Patch> => {
    const state = port.get(), id = state.selectedSession
    if (!id) return {}
    const raw = await read(`/sessions/${encodeURIComponent(taskId(id))}`, signal)
    const detail = detailRecord(record(raw).data, id)
    if (!state.detail || detail.instance_id !== state.detail.instance_id) throw new ReadProblem('invalid')
    const params = new URLSearchParams({ limit: String(RECAP_TURNS), before: cursor(state.recapCursor) })
    const value = await read(`/sessions/${encodeURIComponent(id)}/turns?${params}`, signal)
    const page = checkedTurnPage(value, id, detail.instance_id, state.recapCursor, undefined, state.recapLower)
    if (page.data.length > RECAP_TURNS || (page.next_cursor && state.recapTrail.some((position) => position.before === page.next_cursor))) throw new ReadProblem('invalid')
    const rows = await Promise.all(page.data.map((turn) => readRow(read, turn, signal)))
    signal.throwIfAborted()
    const current = port.get()
    if (current.contextEpoch !== state.contextEpoch || current.selectedSession !== id || current.detail?.instance_id !== detail.instance_id) throw new ReadProblem('invalid')
    return { recap: { rows, next_cursor: page.next_cursor, readAt: Date.now() } }
  }
}

function recapPosition(port: StatePort, direction: RecapDirection): Patch | null {
  const state = port.get()
  if (direction === 'latest') return recapReset()
  if (direction === 'refresh') return {}
  if (direction === 'newer') {
    const previous = state.recapTrail.at(-1)
    return previous ? { recapCursor: previous.before, recapLower: previous.lower,
      recapTrail: state.recapTrail.slice(0, -1), recapPage: state.recapPage - 1 } : null
  }
  if (direction !== 'older') throw new ReadProblem('invalid')
  const next = state.recap?.next_cursor, last = state.recap?.rows.at(-1)?.turn
  if (!next || !last) return null
  if (next === state.recapCursor || state.recapTrail.some((item) => item.before === next) || !Number.isSafeInteger(state.recapPage + 1)) throw new ReadProblem('invalid')
  return { recapCursor: next, recapLower: turnBoundary(last), recapPage: state.recapPage + 1,
    recapTrail: [...state.recapTrail, { before: state.recapCursor, lower: state.recapLower }].slice(-32) }
}

export function createRecapActions(port: StatePort, execute: Execute, read: Work, cancelRead: () => void) {
  return async (direction: RecapDirection) => {
    const state = port.get()
    if (state.busy || !state.access?.task_access || !state.selectedSession) return
    const patch = recapPosition(port, direction)
    if (!patch) return
    cancelRead(); port.set({ ...patch, recap: null })
    await execute(read, { background: true })
  }
}
