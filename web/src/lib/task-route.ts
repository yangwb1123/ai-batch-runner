import { ReadProblem, type Session } from './api'
import { taskId } from './task-values'
import type { SessionQuery } from './workspace'

export type TaskRoute = { session: string; turn: string }
export function parseTaskRoute(hash: string): TaskRoute | null {
  if (!hash.startsWith('#tasks/')) return null
  if (hash.length > 5000) throw new ReadProblem('invalid')
  const parts = hash.slice(1).split('/')
  if (parts.length !== 2 && (parts.length !== 4 || parts[2] !== 'turns')) throw new ReadProblem('invalid')
  return { session: taskId(decodeURIComponent(parts[1])), turn: parts.length === 4 ? taskId(decodeURIComponent(parts[3])) : '' }
}
export function taskRouteHash(route: TaskRoute): string {
  return `#tasks/${encodeURIComponent(taskId(route.session))}` + (route.turn ? `/turns/${encodeURIComponent(taskId(route.turn))}` : '')
}
export function taskRouteUrl(route: TaskRoute, current: string): string {
  const url = new URL(current)
  url.search = ''; url.hash = taskRouteHash(route)
  return url.href
}

export type SessionListReturn = Readonly<{
  marker: string; query: SessionQuery; session: string; instance: string; offset: number; scrollLeft: number;
}>
let sessionListSequence = 0

export function captureSessionListReturn(row: Session, query: SessionQuery, anchor: HTMLAnchorElement): SessionListReturn | null {
  if (location.hash !== '#sessions') return null
  const marker = `${performance.timeOrigin}:${++sessionListSequence}`
  try { history.replaceState({ ...history.state, abrSessionList: marker }, '') }
  catch { return null }
  return { marker, query: { ...query, text: query.text.slice(0, 256) }, session: row.session_id, instance: row.instance_id,
    offset: anchor.getBoundingClientRect().top, scrollLeft: anchor.closest('.table-scroll')?.scrollLeft ?? 0 }
}

export function hasSessionListReturn(point: SessionListReturn): boolean {
  return location.hash === '#sessions' && history.state?.abrSessionList === point.marker
}

export function pushSessionListReturn(point: SessionListReturn): boolean {
  try {
    history.pushState({ abrSessionList: point.marker }, '', '#sessions')
    return true
  } catch { return false }
}

export function restoreSessionListPosition(main: HTMLElement, point: SessionListReturn) {
  const href = taskRouteHash({ session: point.session, turn: '' })
  const links = main.querySelectorAll<HTMLAnchorElement>('#sessions a[href^="#tasks/"]')
  const anchor = Array.from(links).find((link) => link.getAttribute('href') === href)
  if (!anchor) return
  const table = anchor.closest('.table-scroll')
  if (table) table.scrollLeft = point.scrollLeft
  const rect = anchor.getBoundingClientRect(), offset = Math.max(0, Math.min(point.offset, innerHeight - rect.height))
  window.scrollTo(0, window.scrollY + rect.top - offset)
  anchor.focus({ preventScroll: true })
}
