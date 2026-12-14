<script lang="ts">
  import { onMount, tick } from 'svelte'
  import { IrisButton, IrisIcon, IrisBadge, ThemeProvider } from './lib/iris'
  import { createWorkspace, EMPTY_SESSION_QUERY, sessionMatchesQuery, sessionPageForRow, sessionQueryFiltered, type Session } from './lib/workspace'
  import { captureSessionListReturn, hasSessionListReturn, pushSessionListReturn, restoreSessionListPosition, type SessionListReturn } from './lib/task-route'
  import type { InstanceTaskRequest } from './lib/task-catalog'
  import { theme } from './theme'
  import Sidebar from './components/Sidebar.svelte'
  import ReadState from './components/ReadState.svelte'
  import InstanceList from './components/InstanceList.svelte'
  import SessionList from './components/SessionList.svelte'
  import AccessNotes from './components/AccessNotes.svelte'
  import TaskConsole from './components/TaskConsole.svelte'
  import {
    LOCAL_ACCESS_PATTERN, LOCAL_TASK_LIMIT, LocalTasksDisabled, readLocalTasks,
    ReadProblem, validLocalAccess, type LocalTask, type LocalTasks,
  } from './lib/api'
  import { localTime, problems, sessionLabel } from './lib/presentation'

  const headings = { overview: '工作台', instances: '授权实例', sessions: '会话记录', tasks: 'Agent 任务', 'local-tasks': '本机任务' }
  type View = keyof typeof headings
  const descriptions: Record<View, string> = {
    overview: '从项目账本查任务，或进入 Hub 查看授权实例和会话。',
    instances: '查看实例的心跳和项目归属，按实例进入 Agent 任务。',
    sessions: '检索当前 Hub 授权窗口内的会话记录。',
    tasks: '选择项目和会话，跟踪任务、轮次与执行结果。',
    'local-tasks': '查询项目账本里的 Agent、流水线和 Campaign 记录。',
  }
  const workspace = createWorkspace()
  let view = $state<View>('overview')
  let mainView = $state<HTMLElement>()
  let search = $state.raw(EMPTY_SESSION_QUERY)
  let sessionListReturn = $state.raw<SessionListReturn | null>(null), viewRevision = 0
  let dark = $state(false)
  let navigating = $state(false)
  let instanceRequest = $state<InstanceTaskRequest | null>(null), instanceSequence = 0
  const available = $derived($workspace.phase === 'ready')
  const busy = $derived($workspace.phase === 'loading')
  const term = $derived(search.text.trim().toLocaleLowerCase())
  const instances = $derived($workspace.instances.filter((row) => [row.instance_id, row.name, row.project_id].some((value) => value.toLocaleLowerCase().includes(term))))
  const sessions = $derived($workspace.sessions.filter((row) => sessionMatchesQuery(row, search)))
  const overview = $derived(view === 'overview')
  const heading = $derived(headings[view])
  const launchCards = $derived([
    { view: 'local-tasks', title: headings['local-tasks'], icon: 'list', action: '查看本机任务', summary: '查找当前与历史任务。' },
    { view: 'tasks', title: headings.tasks, icon: 'send', action: '管理 Agent 任务', summary: '跟踪轮次、进度和产出。' },
    { view: 'instances', title: headings.instances, icon: 'folder', action: '查看授权实例',
      summary: available ? `已读取 ${$workspace.instances.length} 个实例。` : '查看项目归属与心跳。' },
    { view: 'sessions', title: headings.sessions, icon: 'inbox', action: '查看会话记录',
      summary: available ? `已读取 ${$workspace.sessions.length} 条会话。` : '查找已登记的会话。' },
  ] as const)

  const localLabels = { agent: 'Agent', pipeline: '流水线', direction: 'Campaign' }
  const localFilters = [
    { id: 'all', label: '全部' }, { id: 'current', label: '当前任务' },
    { id: 'history', label: '历史任务' }, { id: 'unknown', label: '状态未知' },
  ] as const
  const localPageSize = 20
  let localSnapshot = $state<LocalTasks | null>(null)
  let localBusy = $state(false)
  let localAccessInput = $state('')
  let localMessage = $state('')
  let localQuery = $state('')
  let localPage = $state(0)
  let localGroup = $state<typeof localFilters[number]['id']>('all')
  let localAccess = ''
  let localRequest: AbortController | null = null
  const localCurrent = $derived(localSnapshot?.tasks ?? [])
  const localCounts = $derived(localCurrent.reduce((counts, row) => {
    counts[row.group] += 1
    return counts
  }, { all: localCurrent.length, current: 0, history: 0, unknown: 0 }))
  const localMatches = $derived(localCurrent.filter(matchesLocalFilter))
  const localRows = $derived(localMatches.slice(localPage * localPageSize, (localPage + 1) * localPageSize))

  function matchesLocalFilter(row: LocalTask) {
    const needle = localQuery.trim().toLocaleLowerCase()
    return (localGroup === 'all' || row.group === localGroup) &&
      [row.title, row.task_id, row.status, sessionLabel(row.status), row.stage, row.agent]
        .some((value) => value.toLocaleLowerCase().includes(needle))
  }

  function lockLocalTasks() {
    localRequest?.abort()
    localRequest = null
    localSnapshot = null
    localBusy = false
    localAccess = ''
    localAccessInput = ''
    localMessage = ''
    localQuery = ''
    localGroup = 'all'
    localPage = 0
  }

  function localProblem(error: unknown, aborted: boolean): string {
    if (aborted) return '读取本机任务超时，请重新连接。'
    if (error instanceof LocalTasksDisabled) return '此工作台尚未配置本机任务来源。'
    if (!(error instanceof ReadProblem)) return problems.unavailable.detail
    if (error.kind === 'forbidden') return '访问码无效，或当前 Snaplink 账号没有该项目的读取授权。'
    if (error.kind === 'login') return '请先使用 Snaplink 登录，再输入本机任务访问码。'
    return problems[error.kind].detail
  }

  async function loadLocalTasks() {
    if (!localAccess || localBusy) return
    const request = new AbortController()
    localRequest = request
    localSnapshot = null
    localMessage = ''
    localPage = 0
    localBusy = true
    const timer = setTimeout(() => request.abort(), 12000)
    try {
      const result = await readLocalTasks(localAccess, request.signal)
      if (localRequest === request) localSnapshot = result
    } catch (error) {
      if (localRequest !== request) return
      localAccess = ''
      localQuery = ''
      localGroup = 'all'
      localMessage = localProblem(error, request.signal.aborted)
    } finally {
      clearTimeout(timer)
      if (localRequest === request) {
        localRequest = null
        localBusy = false
      }
    }
  }

  function connectLocalTasks(event: SubmitEvent) {
    event.preventDefault()
    if (localBusy) return
    const value = localAccessInput.trim()
    localAccessInput = ''
    if (!validLocalAccess(value)) {
      localMessage = '请输入完整的本机任务访问码。'
      return
    }
    localAccess = value
    void loadLocalTasks()
  }

  function usesHubWindow(next: View) {
    return next !== 'tasks' && next !== 'local-tasks'
  }
  function rememberSessionList(row: Session, anchor: HTMLAnchorElement) {
    if (view === 'sessions' && available) sessionListReturn = captureSessionListReturn(row, search, anchor)
  }
  async function resumeSessionList(point: SessionListReturn) {
    const revision = viewRevision
    const current = () => revision === viewRevision && sessionListReturn === point && hasSessionListReturn(point)
    workspace.forget()
    await workspace.refresh()
    if (!current() || search !== EMPTY_SESSION_QUERY) return
    const page = sessionPageForRow($workspace.sessions, point.query, point.session, point.instance)
    if (!available || page === null) {
      sessionListReturn = null
      window.scrollTo(0, 0)
      return
    }
    const restored = { ...point.query, page }
    search = restored
    await tick()
    if (current() && available && search === restored && mainView) restoreSessionListPosition(mainView, point)
  }

  function changeView(next: View) {
    viewRevision++
    if (view === 'local-tasks' && next !== view) lockLocalTasks()
    view = next
    search = EMPTY_SESSION_QUERY
    if (next !== 'tasks') instanceRequest = null
  }
  async function showOverviewStart() {
    await tick()
    if (view !== 'overview' || (location.hash && location.hash !== '#overview')) return
    if (mainView) mainView.scrollTop = 0
    window.scrollTo(0, 0)
  }
  function select(next: View) {
    sessionListReturn = null
    changeView(next)
    location.hash = next
    if (usesHubWindow(next)) void workspace.refresh()
    if (next === 'overview') void showOverviewStart()
  }
  function returnToSessionList() {
    if (view !== 'tasks') return
    const point = sessionListReturn
    if (point && pushSessionListReturn(point)) {
      changeView('sessions')
      void resumeSessionList(point)
    } else select('sessions')
  }
  function openInstance(instanceId: string) {
    if (!available || $workspace.instances.filter((row) => row.instance_id === instanceId).length !== 1) return
    instanceRequest = { sequence: ++instanceSequence, instanceId }; select('tasks')
  }
  function forgetWorkspace() {
    instanceRequest = null; sessionListReturn = null; search = EMPTY_SESSION_QUERY; workspace.forget()
  }
  function toggleTheme() { dark = !dark; theme.setTheme(dark ? 'dark' : 'light') }
  function beginNavigation(event: SubmitEvent) {
    if (navigating) { event.preventDefault(); return }
    navigating = true
    sessionListReturn = null
    lockLocalTasks()
    // Keep the native form connected until its default POST starts.
    // pagehide clears data/requests before the old document can enter BFCache.
  }

  onMount(() => {
    let navigationTimer: ReturnType<typeof setTimeout> | undefined
    const leaving = () => { navigationTimer = setTimeout(() => { navigating = false }, 0) }
    const navigate = () => {
      const name = location.hash ? location.hash.slice(1).split('/')[0] : 'overview'
      if (!Object.hasOwn(headings, name) || name === view) return
      const next = name as View
      changeView(next)
      if (next === 'sessions' && sessionListReturn && hasSessionListReturn(sessionListReturn)) {
        void resumeSessionList(sessionListReturn)
      } else if (usesHubWindow(next)) void workspace.refresh()
      if (next === 'overview') void showOverviewStart()
    }
    navigate()
    window.addEventListener('hashchange', navigate)
    window.addEventListener('beforeunload', leaving)
    void workspace.refresh()
    const forget = () => { lockLocalTasks(); forgetWorkspace() }
    const restore = (event: PageTransitionEvent) => {
      if (event.persisted) { navigating = false; forget(); void workspace.refresh() }
    }
    window.addEventListener('pagehide', forget)
    window.addEventListener('pageshow', restore)
    return () => {
      workspace.dispose()
      lockLocalTasks()
      window.removeEventListener('pagehide', forget)
      window.removeEventListener('pageshow', restore)
      window.removeEventListener('hashchange', navigate)
      window.removeEventListener('beforeunload', leaving)
      clearTimeout(navigationTimer)
    }
  })
</script>

<svelte:head><title>abr · {heading}</title></svelte:head>
<ThemeProvider store={theme}>
  <a class="skip-link" href="#main">跳到主要内容</a>
  <div class="workbench" class:overview-shell={overview}>
    <Sidebar {view} {select} />
    <div class="workspace-body">
      <header class="topbar">
        <div class="breadcrumb"><span>工作空间</span><span class="breadcrumb-separator" aria-hidden="true"><IrisIcon name="chevron-right" size={14} /></span><strong>{heading}</strong></div>
        <div class="topbar-actions" id="account">
          <IrisButton variant="ghost" size="sm" onclick={toggleTheme} aria-label={dark ? '切换浅色主题' : '切换深色主题'}>
            <IrisIcon name={dark ? 'sun' : 'moon'} size={18} />
          </IrisButton>
          {#if available}
            <form action="/auth/logout" method="post" onsubmit={beginNavigation}>
              <IrisButton type="submit" variant="outline" size="sm" disabled={navigating}>退出本地 abr 会话</IrisButton>
            </form>
          {/if}
          <form action="/auth/login" method="post" onsubmit={beginNavigation}>
            <IrisButton type="submit" size="sm" disabled={navigating}>
              {#snippet leading()}<IrisIcon name="log-in" size={16} />{/snippet}
              使用 Snaplink 登录
            </IrisButton>
          </form>
        </div>
      </header>
      <main id="main" class:main-view={overview} bind:this={mainView} tabindex="-1">
        <div class="page-heading">
          <div><h1>{heading}</h1><p>{descriptions[view]}</p></div>
          {#if view === 'local-tasks'}<IrisBadge tone="neutral" variant="outline">只读</IrisBadge>
          {:else if view === 'tasks' && sessionListReturn}
            <IrisButton variant="outline" size="sm" onclick={returnToSessionList}>返回会话列表</IrisButton>
          {:else if view === 'instances' || view === 'sessions'}
            <IrisButton variant="outline" size="sm" onclick={() => select('tasks')}>管理 Agent 任务</IrisButton>
          {/if}
        </div>
        {#if view === 'overview'}{@render launchpad()}{/if}
        <TaskConsole active={view === 'tasks'} contextChanged={forgetWorkspace} {instanceRequest} />
        {#if view === 'local-tasks'}
          {#if !navigating}{@render localTaskPanel()}{/if}
        {:else if view !== 'tasks'}
        <div class="main-grid">
          <div class="main-column">
            {#if !overview}<ReadState snapshot={$workspace} refresh={() => void workspace.refresh()} />{/if}
            <section class="records-panel" aria-labelledby="records-title" aria-busy={busy}>
              <div class="records-heading">
                <h2 id="records-title">{view === 'overview' ? 'Hub 授权记录' : heading}</h2>
                <IrisButton id="refresh" variant="ghost" size="sm" onclick={() => void workspace.refresh()} disabled={busy} aria-label="刷新授权窗口">
                  <IrisIcon name="refresh" size={17} />
                </IrisButton>
              </div>
              {#if overview}
                <div class="overview-read-state"><ReadState snapshot={$workspace} refresh={() => void workspace.refresh()} /></div>
              {:else if view === 'instances'}
                <div class="window-tools">
                  <label class="search"><IrisIcon name="search" size={16} /><input type="search" value={search.text} oninput={(event) => search = { ...search, text: event.currentTarget.value }} maxlength="256" placeholder="筛选实例、项目…" aria-label="筛选已读取窗口" disabled={!available} /></label>
                </div>
              {/if}
              <div class:hub-panes={view === 'overview'}>
                {#if view !== 'sessions'}
                  <div class="hub-pane">
                    {#if view === 'overview'}<div class="subheading"><h3>实例</h3><button class="text-link" onclick={() => select('instances')}>全部实例 <IrisIcon name="arrow-right" size={14} /></button></div>{/if}
                    <InstanceList rows={overview ? instances.slice(0, 6) : instances} {available}
                      filtered={!!term} compact={overview} openTasks={openInstance} />
                  </div>
                {/if}
                {#if view !== 'instances'}
                  <div class="hub-pane">
                    {#if view === 'overview'}<div class="subheading"><h3>会话</h3><button class="text-link" onclick={() => select('sessions')}>全部会话 <IrisIcon name="arrow-right" size={14} /></button></div>{/if}
                    <SessionList rows={overview ? sessions.slice(0, 6) : sessions} {available}
                      filtered={sessionQueryFiltered(search)} taskLinks onTaskOpen={rememberSessionList}
                      filters={view === 'sessions' ? { query: search, source: $workspace.sessions, update: (next) => search = next } : undefined} />
                  </div>
                {/if}
              </div>
              <p class="window-footnote">
                {overview ? '首页每类最多预览 6 条，可打开全部实例或会话继续查看。' : '来自 Hub 授权窗口，每类最多 100 条。'}
              </p>
            </section>
          </div>
          <AccessNotes />
        </div>
        {/if}
      </main>
    </div>
  </div>
</ThemeProvider>

{#snippet launchpad()}
  <section class="launch-grid" aria-label="任务入口">
    {#each launchCards as card (card.view)}
      <article class="launch-card" class:launch-local={card.view === 'local-tasks'}>
        <div class="launch-top">
          <span class="launch-icon"><IrisIcon name={card.icon} size={18} /></span>
          <h2>{card.title}</h2>
        </div>
        <p>{card.summary}</p>
        <div class="launch-action">
          <IrisButton size="sm" variant={card.view === 'local-tasks' ? 'solid' : 'outline'}
            onclick={() => select(card.view)}>{card.action}</IrisButton>
        </div>
      </article>
    {/each}
  </section>
{/snippet}

{#snippet localTaskPanel()}
  <section class="records-panel local-tasks" aria-labelledby="local-tasks-title" aria-busy={localBusy}>
    <header class="records-heading">
      <h2 id="local-tasks-title">{localSnapshot?.project || '连接项目账本'}</h2>
      {#if localSnapshot}
        <div class="local-actions">
          <IrisButton size="sm" variant="outline" onclick={() => void loadLocalTasks()}>刷新记录</IrisButton>
          <IrisButton size="sm" variant="ghost" onclick={lockLocalTasks}>锁定列表</IrisButton>
        </div>
      {/if}
    </header>
    {#if localBusy}
      <p class="local-message" role="status">正在读取本机账本…</p>
    {:else if !localSnapshot}
      <div class="local-unlock">
        <p>使用页面顶部的 Snaplink 登录，再输入项目的只读访问码。</p>
        <form class="task-create" onsubmit={connectLocalTasks} autocomplete="off">
          <label class="task-field">
            本机任务访问码
            <input type="password" autocomplete="off" spellcheck="false" autocapitalize="none"
              maxlength="43" pattern={LOCAL_ACCESS_PATTERN} required bind:value={localAccessInput} />
          </label>
          <IrisButton type="submit" disabled={localBusy}>读取本机任务</IrisButton>
        </form>
        {#if localMessage}<p role="alert">{localMessage}</p>{/if}
      </div>
    {:else}
      <div class="local-tools">
        <label class="task-field">筛选本机任务
          <input type="search" maxlength="128" placeholder="名称、任务编号、阶段…" bind:value={localQuery} oninput={() => { localPage = 0 }} />
        </label>
        <div class="task-filters local-filters" aria-label="本机任务状态筛选">
          {#each localFilters as filter (filter.id)}
            <button type="button" class:chosen={localGroup === filter.id} aria-pressed={localGroup === filter.id}
              aria-label={filter.label} onclick={() => { localGroup = filter.id; localPage = 0 }}>
              {filter.label}<span class="filter-count" aria-hidden="true">{localCounts[filter.id]}</span>
            </button>
          {/each}
        </div>
        <p class="local-summary" role="status">
          匹配 {localMatches.length} 条 / 已读取 {localCurrent.length} 条
          {#if localSnapshot.partial}<span> · 账本窗口观察到 {localSnapshot.observed_count} 条，当前结果不完整</span>{/if}
        </p>
      </div>
      {#if localRows.length}
        <div class="table-scroll">
          <table class="local-table" aria-label="本机任务列表">
            <thead><tr><th scope="col">任务</th><th scope="col">记录状态</th><th scope="col">更新时间</th></tr></thead>
            <tbody>
              {#each localRows as row (row.task_id)}
                <tr>
                  <td class="local-task-main">
                    <span class="record-name">{row.title || '未命名任务'}</span>
                    <span class="record-meta">{localLabels[row.kind]}{row.stage ? ` · ${row.stage}` : ''}{row.agent ? ` · ${row.agent}` : ''}</span>
                    <code class="task-key">{row.task_id}</code>
                  </td>
                  <td class="local-task-state">
                    <span class="session-status" data-state={row.status} data-group={row.group}>{sessionLabel(row.status)}</span>
                    <span class="record-meta">{localFilters.find((filter) => filter.id === row.group)?.label}</span>
                  </td>
                  <td class="time-cell">{localTime(row.updated_at)}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
        {#if localMatches.length > localPageSize}
          <nav class="local-pagination" aria-label="本机任务分页">
            <span>第 {localPage + 1} / {Math.ceil(localMatches.length / localPageSize)} 页</span>
            <div class="local-actions">
              <IrisButton size="sm" variant="outline" disabled={localPage === 0} onclick={() => { localPage -= 1 }}>上一页</IrisButton>
              <IrisButton size="sm" variant="outline" disabled={(localPage + 1) * localPageSize >= localMatches.length} onclick={() => { localPage += 1 }}>下一页</IrisButton>
            </div>
          </nav>
        {/if}
      {:else}
        <p class="local-message">{localCurrent.length ? '已读取的记录中没有符合筛选条件的任务。' : '本次读取的账本窗口里暂无任务记录。'}</p>
      {/if}
      <p class="window-footnote">来源为本机项目账本，每次最多显示 {LOCAL_TASK_LIMIT} 条记录。任务状态以账本记录时间为准。</p>
    {/if}
  </section>
{/snippet}

<style>
  .launch-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-block-end: 16px; }
  .launch-card { display: flex; flex-direction: column; gap: 9px; min-inline-size: 0; padding: 16px; border: 1px solid var(--iris-border); border-radius: 12px; background: var(--iris-background); }
  .launch-local { background: color-mix(in srgb, var(--iris-primary) 8%, var(--iris-background)); border-color: color-mix(in srgb, var(--iris-primary) 30%, var(--iris-border)); }
  .launch-top { display: flex; align-items: center; gap: 8px; min-inline-size: 0; }
  .launch-icon { display: grid; flex: none; place-items: center; inline-size: 32px; block-size: 32px; border-radius: 8px; color: var(--iris-primary); background: color-mix(in srgb, var(--iris-primary) 12%, var(--iris-background)); }
  .launch-card h2 { margin: 0; font-size: 16px; overflow-wrap: anywhere; }
  .launch-card p { margin: 0; color: var(--iris-muted); overflow-wrap: anywhere; }
  .launch-action { margin-block-start: auto; }
  .overview-read-state { margin: 0 20px 16px; }
  .hub-panes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); border-block-start: 1px solid var(--iris-border); }
  .hub-pane { min-inline-size: 0; }
  .hub-panes .hub-pane + .hub-pane { border-inline-start: 1px solid var(--iris-border); }
  .local-tasks .records-heading { flex-wrap: wrap; }
  .local-tasks .records-heading h2 { overflow-wrap: anywhere; }
  .local-actions { display: flex; flex-wrap: wrap; gap: 8px; }
  .local-unlock { display: grid; gap: 16px; max-inline-size: 560px; padding: 0 24px 24px; }
  .local-unlock p, .local-summary { margin: 0; font-size: 14px; color: var(--iris-muted); }
  .local-unlock .task-create { margin: 0; }
  .local-message { margin: 0; padding: 16px 24px 24px; color: var(--iris-muted); }
  .local-tools { display: flex; align-items: end; flex-wrap: wrap; gap: 14px; padding: 0 24px 18px; }
  .local-tools .task-field { max-inline-size: 440px; }
  .local-summary { flex-basis: 100%; }
  .local-filters { flex-wrap: wrap; }
  .local-filters button { flex: none; }
  .filter-count { margin-inline-start: 6px; font-variant-numeric: tabular-nums; }
  .local-table .record-name { font-size: 14px; line-height: 1.55; }
  .local-table tr:hover td { background: color-mix(in srgb, var(--iris-primary) 4%, var(--iris-background)); }
  .task-key { display: block; margin-block-start: 5px; font-size: 11px; color: var(--iris-muted); overflow-wrap: anywhere; }
  .local-task-state { inline-size: 148px; }
  .local-tasks .session-status { white-space: normal; overflow-wrap: anywhere; }
  .local-tasks .session-status[data-group="current"] { color: var(--iris-primary); background: color-mix(in srgb, var(--iris-primary) 10%, var(--iris-background)); }
  .local-pagination { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; padding: 16px 24px; }
  .local-pagination span { font-size: 12px; color: var(--iris-muted); }
  @media (max-width: 1100px) {
    .launch-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (max-width: 1200px) {
    .hub-panes { grid-template-columns: minmax(0, 1fr); }
    .hub-panes .hub-pane + .hub-pane { border-inline-start: 0; border-block-start: 1px solid var(--iris-border); }
  }
  @media (max-width: 600px) {
    .launch-grid { gap: 10px; margin-block-end: 12px; }
    .launch-card { gap: 7px; padding: 12px; }
    .launch-icon { inline-size: 27px; block-size: 27px; }
    .launch-card h2, .launch-card p { font-size: 13px; }
    .overview-read-state { margin-inline: 12px; }
    .local-unlock, .local-message, .local-tools, .local-pagination { padding-inline: 16px; }
    .local-tools .task-field, .local-filters { max-inline-size: none; flex-basis: 100%; }
    .local-unlock .task-create { align-items: stretch; }
    .local-table thead { position: absolute; inline-size: 1px; block-size: 1px; overflow: hidden; clip-path: inset(50%); }
    .local-table tbody tr { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, auto); gap: 8px 12px; padding: 13px 16px; border-block-end: 1px solid var(--iris-border); }
    .local-table td { inline-size: auto; max-inline-size: none; padding: 0; border: 0; }
    .local-task-main { grid-column: 1 / -1; }
    .local-table .time-cell { white-space: normal; text-align: end; align-self: start; }
  }
  @media (max-height: 540px) {
    .launch-grid { gap: 8px; margin-block-end: 10px; }
    .launch-card { gap: 6px; padding: 9px 10px; }
    .launch-icon { inline-size: 24px; block-size: 24px; }
    .launch-card p { display: none; }
    .main-view .records-heading { padding-block: 12px; }
  }
</style>
