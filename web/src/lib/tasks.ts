import { writable } from 'svelte/store'
import type { Fetcher } from './api'
import { taskId, type Detail } from './task-models'
import { catalogQuery } from './task-catalog'
import { dispatchComparisonReset, dispatchReset, dispatchSelectionLost, initial, selection, selectionFacts, turnHistoryReset,
  type Patch, type Tasks, type Work } from './task-state'
import { createTaskReader } from './task-reader'
import { createTaskActions } from './task-actions'
import { createTaskLoop } from './task-loop'
import { createTaskExecution } from './task-execution'
import { createCatalogActions } from './task-catalog-actions'
import { cancellableDispatchTurn, type DispatchCancelTarget } from './task-history'
import { createDispatchActions, createTurnActions, dispatchRequest } from './turn-actions'
import { BATCH_TASKS, batchReset, batchTargets, batchTargetsMatch, createRecapActions, dispatchTargets, dispatchTargetsMatch, recapReset, turnHandoffMatches,
  type BatchPage, type DispatchCompare, type DispatchReview, type RecapDirection, type TurnHandoffSource } from './task-recap'
export type { Tasks } from './task-state'

export function createTasks({ fetcher = fetch, timeoutMs = 12000, pollIntervalMs = 2000 }:
  { fetcher?: Fetcher; timeoutMs?: number; pollIntervalMs?: number } = {}) {
  if (!Number.isInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 12000 ||
      !Number.isInteger(pollIntervalMs) || pollIntervalMs < 10 || pollIntervalMs > 60000) throw new RangeError('invalid task request budget')
  let state: Tasks = initial(), closed = false
  const store = writable<Tasks>(state)
  const set = (patch: Patch) => {
    if (patch.catalog !== undefined && state.batchSelection.length) {
      const targets = batchTargets(state.batchSelection, state.catalog)
      if (!patch.catalog || !targets.length || !batchTargetsMatch(targets, patch.catalog)) patch = { ...patch, ...batchReset() }
    }
    if (patch.dispatch !== undefined && state.dispatchSelection.length) {
      const targets = dispatchTargets(state.dispatchSelection, state.dispatch)
      if (!patch.dispatch) patch = { ...patch, ...dispatchComparisonReset() }
      else if (!targets.length || !dispatchTargetsMatch(targets, patch.dispatch)) patch = { ...patch, ...dispatchSelectionLost() }
    }
    if (patch.dispatchCompare !== undefined && patch.dispatchCompare !== state.dispatchCompare) patch = { ...patch, dispatchReview: null }
    state = { ...state, ...patch }; store.set(state)
  }
  const port = { get: () => state, set }
  const reader = createTaskReader(port, fetcher)
  const loop = createTaskLoop(port, async () => { await sync() }, pollIntervalMs)
  const execution = createTaskExecution(port, timeoutMs, loop.completed)
  const { execute } = execution
  const catalog = createCatalogActions(port, execute, reader.refresh, execution.cancelRead)
  const turns = createTurnActions(port, execute, reader.turnHistory, execution.cancelRead)
  const dispatch = createDispatchActions(port, execute, reader.readDispatch, execution.cancelRead)
  const readRecap = createRecapActions(port, execute, reader.readRecap, execution.cancelRead)
  const actions = createTaskActions(port, execute, fetcher, reader.access, sync)

  const normalView = () => !closed && !state.dispatchOpen
  async function sync() {
    if (closed) return
    if (state.dispatchOpen) await execute(reader.readDispatch, dispatchRequest)
    else await execute(reader.refresh, { background: true })
  }
  async function refresh() {
    if (closed) return
    if (state.dispatchOpen) await dispatch.refresh()
    else await execute(reader.refresh)
  }
  async function setDispatchOpen(open: boolean) {
    if (closed || open === state.dispatchOpen) return
    if (open && (state.busy || !state.access?.task_access)) return
    execution.cancelRead()
    if (!open) {
      set({ ...dispatchReset(), problem: '' }); loop.reset(); return
    }
    // Preserve selection and drafts, but require a fresh authorized read before showing selected content again.
    set({ ...dispatchReset(true), ...selectionFacts(), ...batchReset() })
    await execute(reader.readDispatch, dispatchRequest)
  }
  const inDispatch = () => !closed && state.dispatchOpen && !state.busy && !!state.access?.task_access
  async function cancelDispatchTurn(expected: DispatchCancelTarget): Promise<void> {
    const target = !closed && cancellableDispatchTurn(state, expected)
    if (target) await actions.cancelDispatch(target)
  }
  async function checkDispatchCancel(): Promise<void> {
    const { pending, cancelCheck } = state
    if (closed || state.busy || !state.access?.task_access || state.outcome !== 'unknown' ||
        pending?.kind !== 'cancel' || !pending.dispatchCancel) return
    set({ cancelCheck: null })
    await execute(reader.checkDispatchCancel(pending, cancelCheck), { cancelCheck: true })
  }
  let dispatchDetailSignal: AbortSignal | null = null
  function cancelDispatchDetail() {
    if (!dispatchDetailSignal || dispatchDetailSignal.aborted) return
    execution.cancelRead()
    loop.schedule()
  }
  async function dispatchDetail(work: Work) {
    execution.cancelRead()
    return execute(async (signal) => {
      dispatchDetailSignal = signal
      try { return await work(signal) }
      finally { if (dispatchDetailSignal === signal) dispatchDetailSignal = null }
    }, dispatchRequest)
  }
  function toggleDispatchTurn(id: string) {
    if (!inDispatch() || !state.dispatch?.data.some((row) => row.turn_id === id)) return
    const picks = state.dispatchSelection
    const selected = picks.includes(id)
    if (!selected && picks.length >= BATCH_TASKS) return
    cancelDispatchDetail()
    set({ dispatchSelection: selected ? picks.filter((pick) => pick !== id) : [...picks, id], dispatchCompare: null })
  }
  function clearDispatchComparison() {
    if (closed || !state.dispatchSelection.length) return
    cancelDispatchDetail()
    set(dispatchComparisonReset())
  }
  async function compareDispatchTurns() {
    if (!inDispatch() || !state.dispatchSelection.length || !state.dispatch) return
    set({ dispatchCompare: null })
    await dispatchDetail(reader.readDispatchCompare)
  }
  async function prepareDispatchReview(source: DispatchCompare, query = ''): Promise<void> {
    if (!inDispatch() || state.dispatchCompare !== source) return
    let q: string
    try { q = catalogQuery({ instance_id: '', state: 'all', q: query }).q }
    catch {
      cancelDispatchDetail()
      set({ dispatchReview: { source, targets: [], query: '', hasMore: false,
        reason: '审阅会话搜索条件无效，请输入最多 128 个可见字符。' } })
      return
    }
    set({ dispatchReview: null })
    await dispatchDetail(reader.prepareDispatchReview(source, q))
  }
  async function verifyDispatchReview(review: DispatchReview, session: string): Promise<Detail | null> {
    const matches = () => inDispatch() && state.dispatchReview === review && state.dispatchCompare === review.source &&
      !state.pending && state.outcome !== 'unknown' && !!state.access?.scopes.includes('agent.sessions:write')
    if (!matches()) return null
    let detail: Detail | null = null
    const verified = await dispatchDetail(async (signal) => {
      const result = await reader.verifyDispatchReview(review, session, signal)
      detail = result.detail
      return result.patch
    })
    return verified && matches() ? detail : null
  }
  async function open(id: string, after?: number) {
    if (!normalView() || state.busy || !state.access?.task_access) return
    execution.cancelRead()
    const same = state.selectedSession === taskId(id)
    if (same && after !== undefined && after === state.events?.next_cursor) { await execute(reader.load); return }
    await openTarget(id)
  }
  async function openTarget(id: string, turn = '') {
    if (!normalView() || state.busy || !state.access?.task_access) return
    const session = taskId(id), selectedTurn = turn ? taskId(turn) : ''
    execution.cancelRead()
    set({ ...selection(), selectedSession: session, selectedTurn, turnMode: selectedTurn ? 'fixed' : 'live' })
    await execute(reader.select)
  }
  async function selectTurn(id: string) {
    if (!normalView() || state.busy || !state.selectedSession || !state.access?.task_access) return
    execution.cancelRead()
    set({ selectedTurn: id ? taskId(id) : '', turnMode: id ? 'fixed' : 'live', liveTurn: null, events: null, eventsMore: false, eventsTrimmed: false,
      currentTurn: state.turns?.data.find((turn) => turn.turn_id === id) ?? null })
    await execute(reader.select)
  }
  async function loadEvents() { if (normalView() && state.selectedSession) await execute(reader.load) }
  async function recapRead(direction: RecapDirection) { if (normalView()) await readRecap(direction) }
  function toggleBatch(id: string) {
    if (!normalView() || state.busy || !state.access?.task_access || !state.catalog?.data.some((row) => row.session_id === id)) return
    const picks = state.batchSelection
    if (picks.includes(id)) set({ batchSelection: picks.filter((pick) => pick !== id), batch: null })
    else if (picks.length < BATCH_TASKS) set({ batchSelection: [...picks, id], batch: null })
  }
  function clearBatch() {
    if (!closed && state.batchSelection.length) set(batchReset())
  }
  async function batchRead() {
    if (!normalView() || state.busy || !state.access?.task_access || !state.batchSelection.length || !state.catalog) return
    execution.cancelRead()
    set({ batch: null })
    await execute(reader.readBatch, { background: true })
  }
  async function verifyHandoff(source: BatchPage | TurnHandoffSource, session: string): Promise<Detail | null> {
    const matches = (current: Tasks) => 'rows' in source ? current.batch === source : turnHandoffMatches(current, source)
    if (!normalView() || state.busy || state.pending || state.outcome === 'unknown' || state.syncStopped || state.readAt === null ||
        !matches(state) || !state.access?.task_access || !state.access.scopes.includes('agent.sessions:write')) return null
    const { catalog, contextEpoch } = state
    execution.cancelRead()
    let detail: Detail | null = null
    const verified = await execute(async (signal) => {
      const result = await reader.verifyHandoff(source, session, signal)
      detail = result.detail
      return result.patch
    }, { background: true })
    const current = port.get()
    return verified && matches(current) && current.catalog === catalog && current.contextEpoch === contextEpoch &&
      !current.pending && current.outcome !== 'unknown' ? detail : null
  }
  const verifyBatchHandoff = (source: BatchPage, session: string) => verifyHandoff(source, session)
  const verifyTurnHandoff = (source: TurnHandoffSource, session: string) => verifyHandoff(source, session)
  async function history(before = '') { if (normalView()) await execute(reader.history(before)) }
  async function turnHistory(before = '') {
    if (!normalView() || state.busy) return
    execution.cancelRead()
    if (!before) set(turnHistoryReset())
    await execute(reader.turnHistory(before))
  }
  function clearSelection() {
    if (state.busy || !normalView()) return
    execution.cancelRead(); set(selection())
  }
  function forget() {
    execution.forget(); loop.setActive(false); reader.forget()
    state = initial(state.contextEpoch + 1); store.set(state)
  }
  function setActive(active: boolean) {
    if (closed) return
    if (!active) { execution.cancelRead(); set({ ...recapReset(), ...batchReset(), ...dispatchReset(), cancelCheck: null }) }
    loop.setActive(active)
  }
  return { subscribe: store.subscribe, refresh, sync, open, openTarget, selectTurn, returnToLive: () => selectTurn(''), loadEvents,
    history, turnHistory, recapRead, toggleBatch, clearBatch, batchRead, verifyBatchHandoff, verifyTurnHandoff,
    turnSearch: turns.search, turnNavigate: turns.navigate,
    catalogSearch: async (query: Parameters<typeof catalog.search>[0]) => { if (normalView()) await catalog.search(query) },
    catalogNavigate: async (direction: Parameters<typeof catalog.navigate>[0]) => { if (normalView()) await catalog.navigate(direction) },
    setDispatchOpen, dispatchSearch: dispatch.search, dispatchNavigate: dispatch.navigate, dispatchRefresh: dispatch.refresh,
    cancelDispatchTurn, checkDispatchCancel,
    toggleDispatchTurn, clearDispatchComparison, compareDispatchTurns,
    prepareDispatchReview, verifyDispatchReview,
    act: actions.act, retry: actions.retry, forget, clearSelection, setActive,
    dispose() { closed = true; execution.dispose(); loop.dispose(); forget() } }
}
