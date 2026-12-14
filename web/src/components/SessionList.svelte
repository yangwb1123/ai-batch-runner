<script lang="ts">
  import { IrisBadge, IrisButton, IrisIcon } from '../lib/iris'
  import { displayText, EMPTY_SESSION_QUERY, SESSION_PAGE_SIZE, type Session, type SessionQuery } from '../lib/workspace'
  import { sessionLabel, localTime } from '../lib/presentation'
  import { taskRouteHash } from '../lib/task-route'

  type Filters = { query: SessionQuery; source: Session[]; update: (query: SessionQuery) => void }
  let { rows, available, filtered = false, metadata = false, taskLinks = false, onTaskOpen, filters, id = 'sessions' }: {
    rows: Session[]; available: boolean; filtered?: boolean; metadata?: boolean; taskLinks?: boolean; id?: string
    onTaskOpen?: (row: Session, anchor: HTMLAnchorElement) => void; filters?: Filters
  } = $props()

  const instanceOptions = $derived([...new Set(filters?.source.map((row) => row.instance_id))].sort())
  const statusOptions = $derived([...new Set(filters?.source.map((row) => row.status).filter(Boolean))].sort())
  const pages = $derived(Math.max(1, Math.ceil(rows.length / SESSION_PAGE_SIZE)))
  const page = $derived(Math.min(filters?.query.page ?? 0, pages - 1))
  const visibleRows = $derived(filters ? rows.slice(page * SESSION_PAGE_SIZE, (page + 1) * SESSION_PAGE_SIZE) : rows)
  $effect(() => {
    if (!available || !filters) return
    const { query, update } = filters
    const instance = instanceOptions.includes(query.instance) ? query.instance : ''
    const status = statusOptions.includes(query.status) ? query.status : ''
    const nextPage = instance !== query.instance || status !== query.status ? 0 : page
    if (instance !== query.instance || status !== query.status || nextPage !== query.page) {
      update({ ...query, instance, status, page: nextPage })
    }
  })

  function openTaskLink(event: MouseEvent, row: Session) {
    if (event.defaultPrevented || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey ||
        event.shiftKey || !(event.currentTarget instanceof HTMLAnchorElement)) return
    onTaskOpen?.(row, event.currentTarget)
  }

  function taskHref(session: string): string | null {
    if (metadata || !taskLinks) return null
    try { return taskRouteHash({ session, turn: '' }) }
    catch { return null }
  }
</script>

{#if filters}
  {@const { query, source, update } = filters}
  <div class="window-tools session-filters">
    <label class="search"><IrisIcon name="search" size={16} />
      <input type="search" value={query.text} maxlength="256" aria-label="筛选已读取窗口"
        placeholder="筛选会话、实例…" disabled={!available}
        oninput={(event) => update({ ...query, text: event.currentTarget.value, page: 0 })} />
    </label>
    <label class="session-filter">
      <span>所属实例</span>
      <select value={query.instance} aria-label="筛选会话实例" disabled={!available || !instanceOptions.length}
        onchange={(event) => update({ ...query, instance: event.currentTarget.value, page: 0 })}>
        <option value="">全部实例</option>
        {#each instanceOptions as instance (instance)}<option value={instance}>{instance}</option>{/each}
      </select>
    </label>
    <label class="session-filter">
      <span>记录状态</span>
      <select value={query.status} aria-label="筛选会话状态" disabled={!available || !statusOptions.length}
        onchange={(event) => update({ ...query, status: event.currentTarget.value, page: 0 })}>
        <option value="">全部状态</option>
        {#each statusOptions as status (status)}<option value={status}>{sessionLabel(status)}</option>{/each}
      </select>
    </label>
    {#if available}
      <span class="secondary-copy" role="status">匹配 {rows.length} / {source.length} 条会话</span>
      {#if filtered}<IrisButton size="sm" variant="ghost" onclick={() => update(EMPTY_SESSION_QUERY)}>清空筛选</IrisButton>{/if}
      {#if pages > 1}
        <nav class="session-pagination" aria-label="会话记录分页">
          <IrisButton size="sm" variant="outline" disabled={page === 0} onclick={() => update({ ...query, page: page - 1 })}>上一页</IrisButton>
          <span class="secondary-copy" role="status">第 {page + 1} / {pages} 页</span>
          <IrisButton size="sm" variant="outline" disabled={page + 1 === pages} onclick={() => update({ ...query, page: page + 1 })}>下一页</IrisButton>
        </nav>
      {/if}
    {/if}
  </div>
{/if}

{#if available && rows.length}
  <div class="table-scroll" role="region" aria-label={metadata ? '已授权 Hub 会话表格' : '会话记录表格'}>
    <table>
      <thead><tr><th scope="col">会话 / 标识</th><th scope="col">{metadata ? '项目与实例' : '所属实例'}</th><th scope="col">{metadata ? '会话状态' : '记录状态'}</th><th scope="col">更新时间</th></tr></thead>
      <tbody {id}>
        {#each visibleRows as row (row.session_id)}
          {@const href = taskHref(row.session_id)}
          <tr>
            <td class:session-identity={taskLinks && !metadata}>
              <strong class="record-name">{displayText(row.name, '未声明名称')}</strong>
              <span class="record-meta">{row.session_id}</span>
              {#if href}
                <a class="text-link session-task-link" {href} aria-label={'打开任务记录 ' + row.session_id}
                  onclick={(event) => openTaskLink(event, row)}>
                  打开任务记录 <IrisIcon name="arrow-right" size={13} />
                </a>
              {/if}
            </td>
            <td>{#if metadata}{row.project_id || '项目未声明'}<span class="record-meta">{row.instance_id}</span>{:else}{row.instance_id}{/if}</td>
            <td><IrisBadge tone={metadata ? 'neutral' : row.status === 'failed' ? 'danger' : row.status === 'running' ? 'primary' : 'neutral'} variant="subtle">{sessionLabel(row.status)}</IrisBadge></td>
            <td class="time-cell">{row.updated_at === null ? '未追踪' : localTime(row.updated_at)}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
{:else}
  <div class="list-empty" {id}>
    <span class="empty-icon"><IrisIcon name={available ? 'inbox' : 'lock'} size={24} /></span>
    <h3>{available ? filtered ? '没有匹配的会话' : '授权窗口暂无会话' : '会话数据尚不可用'}</h3>
    <p>{metadata ? '请核对 Hub 的 Gateway 登记和实例授权。空窗口不代表本机没有 Agent 任务。' : available ? filtered ? '调整筛选条件以查看当前授权窗口中的会话。' : '在线实例不一定有登记会话。请核对 Gateway 与当前授权范围。' : '完成登录后可以查看授权会话；本页面不提供发送指令或取消任务。'}</p>
  </div>
{/if}

<style>
  .session-filters { justify-content: flex-start; gap: 10px 16px; }
  .session-filter { display: flex; align-items: center; gap: 6px; min-inline-size: 0; color: var(--iris-muted); font-size: 12px; }
  .session-filter select { min-inline-size: 0; max-inline-size: min(180px, 52vw); padding: 6px 8px; border: 1px solid var(--iris-border); border-radius: 8px; background: var(--iris-surface); color: var(--iris-foreground); }
  .session-pagination { display: flex; align-items: center; gap: 8px; white-space: nowrap; }
  .session-task-link { margin-block-start: 4px; min-block-size: 24px; white-space: nowrap; }
  @media (max-width: 600px) {
    .session-identity { min-inline-size: 156px; }
  }
</style>
