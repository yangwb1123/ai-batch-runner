import { turnQuery, turnBoundary, type TurnQuery } from './turn-query'
import { DISPATCH_HISTORY_LIMIT, dispatchQuery, type DispatchQuery } from './task-history'
import { dispatchReset, turnHistoryReset, type Execute, type Patch, type StatePort, type Work } from './task-state'

export function createTurnActions(port: StatePort, execute: Execute, history: (before: string) => Work, cancelRead: () => void) {
  async function change(patch: Patch) {
    if (port.get().dispatchOpen || port.get().busy || !port.get().access?.task_access || !port.get().selectedSession) return
    cancelRead(); port.set({ ...patch, turns: null, turnHistoryReadAt: null })
    await execute(history(port.get().turnHistoryCursor))
  }
  async function search(value: TurnQuery) {
    try { await change({ ...turnHistoryReset(), turnQuery: turnQuery(value) }) }
    catch { port.set({ problem: '轮次搜索条件无效。请输入最多128个字符的可见指令内容或轮次ID。' }) }
  }
  async function navigate(direction: 'first' | 'previous' | 'next') {
    const state = port.get()
    if (direction === 'first') { await change({ ...turnHistoryReset(), turnQuery: state.turnQuery }); return }
    if (direction === 'previous') {
      const previous = state.turnHistoryTrail.at(-1)
      if (previous) await change({ turnHistoryCursor: previous.before, turnHistoryLower: previous.lower,
        turnHistoryTrail: state.turnHistoryTrail.slice(0, -1), turnHistoryPage: state.turnHistoryPage - 1 })
      return
    }
    const next = state.turns?.next_cursor, last = state.turns?.data.at(-1)
    if (!next || !last) return
    if (next === state.turnHistoryCursor || state.turnHistoryTrail.some((page) => page.before === next) || !Number.isSafeInteger(state.turnHistoryPage + 1)) {
      port.set({ turns: null, turnHistoryReadAt: null, problem: '轮次分页没有推进，请重新搜索或返回首页。' }); return
    }
    await change({ turnHistoryCursor: next, turnHistoryLower: turnBoundary(last), turnHistoryPage: state.turnHistoryPage + 1,
      turnHistoryTrail: [...state.turnHistoryTrail, { before: state.turnHistoryCursor, lower: state.turnHistoryLower }].slice(-32) })
  }
  return { search, navigate }
}

export const dispatchRequest = { background: true, dispatch: true } as const

export function createDispatchActions(port: StatePort, execute: Execute, read: Work, cancelRead: () => void) {
  const available = () => port.get().dispatchOpen && !port.get().busy && !!port.get().access?.task_access
  async function change(patch: Patch) {
    if (!available()) return
    cancelRead(); port.set({ ...patch, dispatch: null })
    await execute(read, dispatchRequest)
  }
  async function search(query: DispatchQuery) {
    if (!available()) return
    try { await change(dispatchReset(true, dispatchQuery(query))) }
    catch {
      cancelRead()
      port.set({ ...dispatchReset(true, port.get().dispatchQuery), problem: '派发历史筛选条件无效。' })
    }
  }
  async function navigate(direction: 'latest' | 'newer' | 'older') {
    const state = port.get()
    if (direction === 'latest') { await change(dispatchReset(true, state.dispatchQuery)); return }
    if (direction === 'newer') {
      const previous = state.dispatchTrail.at(-1)
      if (previous) await change({ dispatchPosition: previous, dispatchTrail: state.dispatchTrail.slice(0, -1),
        dispatchIndex: state.dispatchIndex - 1 })
      return
    }
    const page = state.dispatch, last = page?.data.at(-1)
    if (direction !== 'older' || !page?.next_cursor || !last || !Number.isSafeInteger(state.dispatchIndex + 1)) return
    const prior = { ...state.dispatchPosition, turnIds: page.data.map((turn) => turn.turn_id) }
    await change({ dispatchPosition: { before: page.next_cursor, lower: turnBoundary(last), turnIds: [] },
      dispatchTrail: [...state.dispatchTrail, prior].slice(-DISPATCH_HISTORY_LIMIT), dispatchIndex: state.dispatchIndex + 1 })
  }
  async function refresh() {
    if (!available()) return
    cancelRead()
    await execute(read, dispatchRequest)
  }
  return { search, navigate, refresh }
}
