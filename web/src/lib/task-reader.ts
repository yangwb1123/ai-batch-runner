import { ReadProblem, readList, type Fetcher } from './api'
import { accessRecord, detailRecord, operationPage, receiptRecord, record, type Access, type Detail } from './task-models'
import { taskRequest, TaskHTTPError, type Action } from './task-api'
import { createSelectionReader } from './task-selection'
import { facts, selection, catalogReset, dispatchSelectionLost, type CancelCheck, type Patch, type StatePort, type Tasks, type Work } from './task-state'
import { cursor } from './task-values'
import { CatalogReadProblem, catalogPage, catalogPath, type CatalogPage, type CatalogQuery } from './task-catalog'
import { batchReset, batchReviewTargets, batchTargets, batchTargetsMatch, createRecapReader, readBatchRows, dispatchReviewEntries,
  dispatchTargets, dispatchTargetsMatch, handoffTargets, readDispatchRows, readDispatchTurn, turnHandoffMatches, turnHandoffTargets,
  type BatchPage, type DispatchCompare, type DispatchReview, type DispatchReviewWorkspace, type TurnHandoffSource } from './task-recap'
import { checkedTurnPage, exactTurnPath } from './turn-query'
import { dispatchPage, dispatchPath, turnStatusRecord, type DispatchEntry } from './task-history'

export function createTaskReader(port: StatePort, fetcher: Fetcher) {
  let context = '', instanceScope: string | undefined
  const binding = (permission: Access) => JSON.stringify([permission.context, permission.mode, permission.task_access, [...permission.scopes].sort()])
  const read = (path: string, signal: AbortSignal) => taskRequest(`/web/api${path}`, signal, fetcher)
  const access = async (signal: AbortSignal) => accessRecord(record(await read('/access', signal)).data)
  const selected = createSelectionReader(port, read)
  const recap = createRecapReader(port, read)

  function observe(permission: Access) {
    const state = port.get(), current = binding(permission)
    if (context && context !== current) {
      port.set({ ...facts(), ...selection(), ...catalogReset(), contextEpoch: state.contextEpoch + 1,
        pending: null, receipt: null, tracking: null, problem: '登录上下文已切换，请重新选择任务。先前未知写入不会重放。' })
    } else if (context && instanceScope !== permission.instance_scope && state.cancelCheck) {
      port.set({ cancelCheck: null })
    }
    context = current
    instanceScope = permission.instance_scope
  }
  async function authorized(work: (permission: Access) => Promise<Patch>, signal: AbortSignal, stamp = true): Promise<Patch> {
    const permission = await access(signal)
    signal.throwIfAborted(); observe(permission)
    const patch = await work(permission), current = await access(signal)
    signal.throwIfAborted()
    if (binding(current) !== binding(permission)) throw new TaskHTTPError(403)
    observe(current)
    return { ...patch, access: current, initialized: true, ...(stamp ? { readAt: Date.now() } : {}) }
  }
  async function track(signal: AbortSignal): Promise<Patch> {
    const pending = port.get().tracking
    if (!pending) return {}
    const route = pending.kind === 'create' ? 'session-requests' : 'session-close-requests'
    const receipt = receiptRecord(await read(`/${route}/${encodeURIComponent(pending.id)}`, signal), pending.kind, pending.target)
    if (receipt.id !== pending.id) throw new TaskHTTPError(409)
    const opening = pending.kind === 'create' && receipt.status === 'created'
    return { receipt, tracking: receipt.status === 'queued' ? pending : null,
      ...(opening ? { ...selection(), selectedSession: receipt.session_id } : {}) }
  }
  async function catalog(signal: AbortSignal) {
    const state = port.get(), query = state.catalogQuery
    try {
      const raw = await read(catalogPath(query, state.catalogAfter), signal)
      const page = catalogPage(raw, query, state.catalogAfter, state.catalogLower)
      if (page.next_cursor && state.catalogTrail.some((item) => item.after === page.next_cursor)) throw new TaskHTTPError(409)
      return { catalog: page, sessions: page.data }
    } catch (error) {
      if ((error instanceof TaskHTTPError && [400, 409].includes(error.status)) ||
          (error instanceof ReadProblem && error.kind === 'invalid')) throw new CatalogReadProblem()
      throw error
    }
  }
  const refresh: Work = (signal) => authorized(async (permission) => {
    const [instances, directory] = await Promise.all([
      readList('instances', signal, fetcher), permission.task_access ? catalog(signal)
        : readList('sessions', signal, fetcher).then((sessions) => ({ sessions, catalog: null })),
    ])
    if (!permission.task_access) return { ...selection(), ...catalogReset(), instances, ...directory, operations: null }
    const tracked = await track(signal)
    signal.throwIfAborted()
    // Read with confirmed request facts, but publish only after the closing identity check.
    const effective = { ...port.get(), ...tracked }
    const [operations, detail] = await Promise.all([
      read('/session-operations?limit=20', signal).then((value) => operationPage(value)), selected.selected(signal, true, effective),
    ])
    return { instances, ...directory, operations, ...tracked, ...detail }
  }, signal)
  const select: Work = (signal) => authorized((permission) => permission.task_access
    ? selected.selected(signal, false) : Promise.reject(new TaskHTTPError(403)), signal)
  const load: Work = (signal) => authorized((permission) => permission.task_access
    ? selected.selected(signal) : Promise.reject(new TaskHTTPError(403)), signal)
  const history = (before: string): Work => (signal) => authorized(async (permission) => {
    if (!permission.task_access) throw new TaskHTTPError(403)
    const raw = await read(`/session-operations?limit=20&before=${encodeURIComponent(cursor(before))}`, signal)
    return { operations: operationPage(raw, before) }
  }, signal)
  const turnHistory = (before: string): Work => (signal) => authorized((permission) => permission.task_access
    ? selected.history(before, signal) : Promise.reject(new TaskHTTPError(403)), signal)
  async function dispatchWindow(state: Tasks, signal: AbortSignal) {
    const { dispatchQuery, dispatchPosition, dispatchTrail } = state
    const raw = await read(dispatchPath(dispatchQuery, dispatchPosition.before), signal)
    return { ...dispatchPage(raw, dispatchQuery, dispatchPosition, dispatchTrail), readAt: Date.now() }
  }
  const readDispatch: Work = (signal) => authorized(async (permission) => {
    const state = port.get()
    if (!state.dispatchOpen) return {}
    if (!permission.task_access) throw new TaskHTTPError(403)
    const [dispatch, instances] = await Promise.all([
      dispatchWindow(state, signal), readList('instances', signal, fetcher),
    ])
    return { instances, dispatch }
  }, signal, false)
  const readDispatchCompare: Work = async (signal) => {
    const expected = port.get()
    const targets = dispatchTargets(expected.dispatchSelection, expected.dispatch)
    if (!expected.dispatchOpen || !targets.length) return {}
    const matches = () => {
      const current = port.get()
      return current.dispatchOpen && current.contextEpoch === expected.contextEpoch &&
        current.dispatchSelection === expected.dispatchSelection && current.dispatch === expected.dispatch
    }
    const patch = await authorized(async (permission) => {
      if (!permission.task_access) throw new TaskHTTPError(403)
      if (!matches()) return {}
      const rows = await readDispatchRows(read, targets, signal)
      if (!matches()) return {}
      // A fresh page rechecks exact instance grants and the current filter before showing replies.
      const closing = await dispatchWindow(expected, signal)
      if (!dispatchTargetsMatch(targets, closing)) return { dispatch: closing, ...dispatchSelectionLost() }
      return { dispatchCompare: { rows, readAt: Date.now() } }
    }, signal, false)
    return matches() ? patch : {}
  }
  const checkDispatchCancel = (action: Action, previous: CancelCheck | null): Work => async (signal) => {
    const expected = port.get(), original = action.dispatchCancel
    const matches = () => {
      const current = port.get()
      return current.pending === action && current.outcome === 'unknown' &&
        current.contextEpoch === expected.contextEpoch && current.cancelCheck === expected.cancelCheck
    }
    if (action.kind !== 'cancel' || !original || !matches()) return {}
    let checkedScope: string | undefined
    const patch = await authorized(async (permission) => {
      if (!matches()) return {}
      if (!permission.task_access || permission.context !== action.context) throw new TaskHTTPError(403)
      if (!permission.instance_scope) return { problem: '当前 Hub 未提供实例授权范围。请先保留原请求，等待可以安全核对时再试。' }
      checkedScope = permission.instance_scope
      const raw = await read(`/turns/${encodeURIComponent(original.turn_id)}`, signal)
      const turn = turnStatusRecord(record(raw).data, original.session_id, original.turn_id)
      const lastUpdate = previous?.turn.updated_at ?? original.created_at
      if (turn.instance_id !== original.instance_id || turn.created_at !== original.created_at ||
          turn.updated_at < Math.max(turn.created_at, lastUpdate)) throw new ReadProblem('invalid')
      if (!matches()) return {}
      const detail = await handoffDetail(original.session_id, signal)
      if (detail.instance_id !== original.instance_id) throw new ReadProblem('invalid')
      const released = ['completed', 'failed', 'interrupted', 'cancelled'].includes(turn.state)
      const cancelCheck = Object.freeze({ turn: Object.freeze(turn), readAt: Date.now(), released })
      return { cancelCheck, ...(released ? { outcome: 'none', pending: null } as const : {}) }
    }, signal, false)
    if (!matches()) return {}
    if (checkedScope && patch.access?.instance_scope !== checkedScope) return { access: patch.access, cancelCheck: null,
      problem: '核对期间实例授权范围已变化，原取消请求仍需核对。' }
    return patch
  }
  const readRecap: Work = (signal) => authorized((permission) => permission.task_access
    ? recap(signal) : Promise.reject(new TaskHTTPError(403)), signal, false)
  const readBatch: Work = async (signal) => {
    const expected = port.get()
    const targets = batchTargets(expected.batchSelection, expected.catalog)
    if (!targets.length) return {}
    const matches = () => {
      const current = port.get()
      return current.contextEpoch === expected.contextEpoch && current.batchSelection === expected.batchSelection &&
        current.catalog === expected.catalog
    }
    const patch = await authorized(async (permission) => {
      if (!permission.task_access) throw new TaskHTTPError(403)
      if (!matches()) return {}
      const rows = await readBatchRows(read, targets, signal)
      if (!matches()) return {}
      // A narrowed instance grant can leave the login context and scopes unchanged.
      const closing = await catalog(signal)
      if (!batchTargetsMatch(targets, closing.catalog)) return { ...closing, ...batchReset(),
        problem: '已选任务已离开当前可见列表。请重新选择要查看的任务。' }
      return { batch: { rows, readAt: Date.now() } }
    }, signal, false)
    return matches() ? patch : {}
  }
  async function handoffDetail(session: string, signal: AbortSignal): Promise<Detail> {
    const raw = await read(`/sessions/${encodeURIComponent(session)}`, signal)
    return detailRecord(record(raw).data, session)
  }
  function canReceiveDraft(detail: Detail) {
    return detail.online && detail.controllable && !detail.frozen && !['closed', 'closing'].includes(detail.status)
  }
  async function reviewSourceDetails(entries: DispatchEntry[], signal: AbortSignal) {
    const { instance_id: instance } = entries[0]
    if (entries.some((entry) => entry.instance_id !== instance)) return null
    const sessions = [...new Set(entries.map((entry) => entry.session_id))]
    const details = await Promise.all(sessions.map((session) => handoffDetail(session, signal)))
    if (details.some((detail) => detail.instance_id !== instance)) throw new ReadProblem('invalid')
    const project = details[0].project_binding
    return project && details.every((detail) => detail.project_binding === project) ? { instance, project, details } : null
  }
  async function dispatchReviewDirectory(workspace: DispatchReviewWorkspace, q: string, signal: AbortSignal) {
    const query: CatalogQuery = { instance_id: workspace.instance, state: 'all', q }
    const page = catalogPage(await read(catalogPath(query), signal), query)
    return { targets: handoffTargets(workspace.instance, workspace.project, page), hasMore: !!page.next_cursor }
  }
  function dispatchReviewContext(source: DispatchCompare) {
    const expected = port.get(), entries = dispatchReviewEntries(expected, source)
    const matches = () => {
      const current = port.get()
      return current.dispatchOpen && current.dispatchCompare === source && current.contextEpoch === expected.contextEpoch &&
        current.dispatchSelection === expected.dispatchSelection && current.dispatch === expected.dispatch
    }
    const closing = async (signal: AbortSignal): Promise<Patch | null> => {
      const page = await dispatchWindow(expected, signal)
      return dispatchTargetsMatch(entries, page) ? null : { dispatch: page, ...dispatchSelectionLost() }
    }
    return { entries, matches, closing }
  }
  const prepareDispatchReview = (source: DispatchCompare, query: string): Work => async (signal) => {
    const { entries, matches, closing } = dispatchReviewContext(source)
    if (!entries.length) return {}
    const patch = await authorized(async (permission) => {
      if (!permission.task_access) throw new TaskHTTPError(403)
      if (!matches()) return {}
      const scope = await reviewSourceDetails(entries, signal)
      if (!matches()) return {}
      const workspace = scope ? { instance: scope.instance, project: scope.project } : undefined
      const directory = workspace ? await dispatchReviewDirectory(workspace, query, signal) : { targets: [], hasMore: false,
        reason: '所选轮次未能核实为同一项目和实例。仍可复制审阅简报。' }
      if (!matches()) return {}
      const check = await closing(signal)
      if (check) return check
      return { dispatchReview: { source, workspace, query, ...directory } }
    }, signal, false)
    return matches() ? patch : {}
  }
  async function verifyDispatchReview(review: DispatchReview, session: string, signal: AbortSignal) {
    const { entries, matches, closing } = dispatchReviewContext(review.source)
    const workspace = review.workspace, target = review.targets.find((entry) => entry.session_id === session)
    const current = () => matches() && port.get().dispatchReview === review && !port.get().pending && port.get().outcome !== 'unknown'
    if (!entries.length || !workspace || !target || !current()) return { detail: null, patch: {} }
    let destination: Detail | null = null
    const patch = await authorized(async (permission) => {
      if (!permission.task_access || !permission.scopes.includes('agent.sessions:write')) throw new TaskHTTPError(403)
      if (!current()) return {}
      const scope = await reviewSourceDetails(entries, signal)
      if (!scope || scope.instance !== workspace.instance || scope.project !== workspace.project) return { dispatchReview: {
        ...review, workspace: undefined, targets: [], hasMore: false, reason: '来源项目或实例已变化，请重新核对后读取审阅会话。' } }
      if (!current()) return {}
      const detail = scope.details.find((item) => item.session_id === session) ?? await handoffDetail(session, signal)
      if (detail.instance_id !== workspace.instance || detail.project_binding !== workspace.project) throw new ReadProblem('invalid')
      await Promise.all(entries.map((entry) => readDispatchTurn(read, entry, signal)))
      if (!current()) return {}
      const directory = await dispatchReviewDirectory(workspace, review.query, signal)
      const check = await closing(signal)
      if (check) return check
      const targets = canReceiveDraft(detail) ? directory.targets : directory.targets.filter((entry) => entry.session_id !== session)
      if (!targets.some((entry) => entry.session_id === session)) return { dispatchReview: {
        ...review, ...directory, targets, reason: '所选审阅会话已不可用，请重新选择。' } }
      destination = detail
      return {}
    }, signal, false)
    signal.throwIfAborted()
    return current() ? { detail: destination, patch } : { detail: null, patch: {} }
  }
  async function verifyHandoffTurn(source: TurnHandoffSource, target: Detail, signal: AbortSignal): Promise<boolean> {
    const detail = target.session_id === source.session ? target : await handoffDetail(source.session, signal)
    if (detail.instance_id !== source.instance || detail.project_binding !== source.project) throw new ReadProblem('invalid')
    const raw = await read(exactTurnPath(source.session, source.turn), signal)
    const page = checkedTurnPage(raw, source.session, source.instance)
    if (page.next_cursor || page.data.length > 1 || (page.data[0] && page.data[0].turn_id !== source.turn)) throw new ReadProblem('invalid')
    return page.data.length === 1
  }
  async function verifyHandoff(source: BatchPage | TurnHandoffSource, session: string, signal: AbortSignal) {
    const expected = port.get()
    const sources = 'rows' in source ? source.rows.map((row) => row.session) : null
    const targets = (page: CatalogPage | null) => 'rows' in source ? batchReviewTargets(source, page) : turnHandoffTargets(source, page)
    const target = targets(expected.catalog).find((row) => row.session_id === session)
    const matches = () => {
      const current = port.get()
      return current.contextEpoch === expected.contextEpoch && current.catalog === expected.catalog &&
        !current.pending && current.outcome !== 'unknown' &&
        ('rows' in source ? current.batch === source : turnHandoffMatches(current, source))
    }
    if (!target || !matches()) return { detail: null, patch: {} }
    let destination: Detail | null = null
    const patch = await authorized(async (permission) => {
      if (!permission.task_access || !permission.scopes.includes('agent.sessions:write')) throw new TaskHTTPError(403)
      if (!matches()) return {}
      const detail = await handoffDetail(session, signal)
      if (detail.instance_id !== target.instance_id || detail.project_binding !== target.project_binding) throw new ReadProblem('invalid')
      if (!matches()) return {}
      if ('turn' in source && !await verifyHandoffTurn(source, detail, signal)) {
        return { ...selection(), problem: '来源轮次已不在当前授权记录中，请重新打开来源。' }
      }
      if (!matches()) return {}
      const closing = await catalog(signal)
      // Revalidate fixed source bindings without rereading in-progress replies.
      if (sources && !batchTargetsMatch(sources, closing.catalog)) return { ...closing, ...batchReset(),
        problem: '审阅来源已离开当前授权列表，请重新读取。' }
      const eligible = targets(closing.catalog).some((row) => row.session_id === session)
      if (!eligible || !canReceiveDraft(detail)) {
        return { ...closing, problem: '目标会话已不可用于审阅交接，请重新选择。' }
      }
      destination = detail
      return {}
    }, signal, false)
    signal.throwIfAborted()
    return matches() ? { detail: destination, patch } : { detail: null, patch: {} }
  }
  return { refresh, select, load, history, turnHistory, readDispatch, readDispatchCompare, checkDispatchCancel, prepareDispatchReview, verifyDispatchReview,
    readRecap, readBatch, verifyHandoff, access, forget() { context = ''; instanceScope = undefined } }
}
