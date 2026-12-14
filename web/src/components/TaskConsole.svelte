<script lang="ts">
  import { onMount } from 'svelte'
  import { IrisButton, IrisIcon, IrisBadge } from '../lib/iris'
  import { createTasks, type Tasks } from '../lib/tasks'
  import { createDrafts } from '../lib/drafts'
  import { appendReference, type DraftReference } from '../lib/result-followup'
  import { appendDraft, exportDraft, draftMatches, mergeDraftText, type DraftTarget } from '../lib/draft-file'
  import { exportMatches, exportTurnRecord, exportTurnReport, type ExportTarget } from '../lib/task-export'
  import { BATCH_TASKS, batchReviewTargets, turnHandoffSource, turnHandoffMatches, turnHandoffTargets,
    type TurnHandoffSource } from '../lib/task-recap'
  import { renderBatchBrief, renderTurnHandoffBasis } from '../lib/task-report'
  import { appendPromptReuse, type PromptReference } from '../lib/prompt-reuse'
  import type { ResultFormat } from './ResultDownloads.svelte'
  import { parseTaskRoute, taskRouteHash, type TaskRoute } from '../lib/task-route'
  import { instanceTaskQuery, type InstanceTaskRequest } from '../lib/task-catalog'
  import type { CatalogEntry, CatalogQuery } from '../lib/task-catalog'
  import { localTime, sessionLabel } from '../lib/presentation'
  import TaskHandoff from './TaskHandoff.svelte'
  import TaskRecapRound from './TaskRecapRound.svelte'
  import '../recap.css'
  import TaskList from './TaskList.svelte'
  import TaskCreate from './TaskCreate.svelte'
  import TaskDetail from './TaskDetail.svelte'
  import TaskOperations from './TaskOperations.svelte'
  import SessionList from './SessionList.svelte'
  let { active, contextChanged, instanceRequest = null }: {
    active: boolean; contextChanged: () => void; instanceRequest?: InstanceTaskRequest | null
  } = $props()
  const tasks = createTasks(), drafts = createDrafts()
  const consumedReferences = new WeakSet<DraftReference>()
  const consumedDrafts = new WeakSet<DraftTarget | PromptReference>()
  const requestLabels = { create: '创建会话', send: '发送指令', cancel: '请求取消轮次', close: '关闭会话' }
  let instance = $state(''), creating = $state(false), suspended = $state(false), visible = $state(true)
  let prompt = $state(''), draftProblem = $state(''), routeProblem = $state(''), draftSession = '', draftEpoch = -1
  let entryProblem = $state(''), metadataInstance = $state(''), handledEntry = 0
  let readyInstance = $state<{ request: InstanceTaskRequest; epoch: number } | null>(null)
  const metadataRows = $derived($tasks.sessions.filter((row) => !metadataInstance || row.instance_id === metadataInstance))
  let route = $state<TaskRoute | null>(null), routing = $state(false)
  let batchMode = $state(false), reviewBatch = $state.raw<Tasks['batch']>(null)
  let reviewText = $state(''), reviewProblem = $state(''), reviewCopy = $state('')
  let batchLoading = $state(false)
  let nextStep = $state.raw<{ source: TurnHandoffSource; basis: string } | null>(null)
  let handedOff = $state<{ session: string; epoch: number; kind: 'review' | 'next' } | null>(null)
  const reviewTargets = $derived(batchReviewTargets(reviewBatch, $tasks.catalog))
  const turnSource = $derived(turnHandoffSource($tasks))
  const nextTargets = $derived(turnHandoffTargets(nextStep?.source ?? null, $tasks.catalog))
  const stepVisible = $derived(!!nextStep && turnHandoffMatches($tasks, nextStep.source))
  const batchAvailable = $derived(active && visible && !suspended && !!$tasks.access?.task_access)
  const batchLocked = $derived($tasks.busy || $tasks.syncStopped || $tasks.readAt === null)
  let lastTaskRoute = $state<(TaskRoute & { epoch: number }) | null>(null)
  const write = $derived($tasks.access?.scopes.includes('agent.sessions:write') ?? false)
  const nextBasis = $derived(write && batchAvailable && turnSource && !nextStep ? renderTurnHandoffBasis($tasks) : '')
  const cancel = $derived($tasks.access?.scopes.includes('agent.turns:cancel') ?? false)
  const locked = $derived($tasks.busy || $tasks.outcome === 'unknown')
  const close = $derived($tasks.instances.find((row) => row.instance_id === $tasks.detail?.instance_id)?.session_close_supported === true)
  async function enterInstance(request: InstanceTaskRequest) {
    const epoch = $tasks.contextEpoch
    batchMode = false; void tasks.setDispatchOpen(false)
    await tasks.refresh()
    if (active && !suspended && instanceRequest?.sequence === request.sequence && epoch === $tasks.contextEpoch) {
      readyInstance = { request, epoch }
    }
  }
  $effect(() => {
    if (!active || !instanceRequest || instanceRequest.sequence <= handledEntry || !$tasks.initialized ||
        $tasks.busy || $tasks.refreshing || suspended) return
    handledEntry = instanceRequest.sequence; entryProblem = ''; readyInstance = null
    if ($tasks.outcome === 'unknown') { entryProblem = '先前提交结果未知。请先核对原请求，再从实例列表重新选择任务。'; return }
    void enterInstance(instanceRequest)
  })
  $effect(() => {
    if (!readyInstance) return
    if (!active || suspended || instanceRequest?.sequence !== readyInstance.request.sequence || readyInstance.epoch !== $tasks.contextEpoch) {
      readyInstance = null; return
    }
    if ($tasks.busy || $tasks.refreshing || route || routing) return
    const request = readyInstance.request; readyInstance = null
    if ($tasks.outcome === 'unknown') { entryProblem = '先前提交结果未知。请先核对原请求，再从实例列表重新选择任务。'; return }
    try {
      const query = instanceTaskQuery(request, $tasks.instances)
      if ($tasks.access?.task_access) { metadataInstance = ''; void tasks.catalogSearch(query) }
      else if ($tasks.access) metadataInstance = query.instance_id
      else throw Error('missing access')
    } catch { entryProblem = '该实例不在当前授权窗口中，请重新读取实例列表后选择。' }
  })
  function toggleDispatch() {
    if (!batchAvailable || $tasks.busy) return
    batchMode = false; creating = false
    void tasks.setDispatchOpen(!$tasks.dispatchOpen)
  }
  function browseTasks(state: CatalogQuery['state']) {
    if (!active || locked || !$tasks.access?.task_access) return
    void tasks.setDispatchOpen(false); entryProblem = ''; void tasks.catalogSearch({ ...$tasks.catalogQuery, state })
  }
  function resetReview() {
    reviewBatch = null; reviewText = ''; reviewProblem = ''; reviewCopy = ''
  }
  $effect(() => {
    if (!batchAvailable) batchMode = false
    if (!batchMode || !batchAvailable || reviewBatch !== $tasks.batch) resetReview()
  })
  $effect(() => {
    if (nextStep && (batchMode || !batchAvailable || !turnHandoffMatches($tasks, nextStep.source))) nextStep = null
    if (handedOff && (handedOff.epoch !== $tasks.contextEpoch || !batchAvailable)) handedOff = null
  })
  async function readBatch() {
    if (batchLoading) return
    batchLoading = true
    try { await tasks.batchRead() }
    finally { batchLoading = false }
  }
  async function copyBatchReview() {
    const batch = $tasks.batch
    if (!batchAvailable || batchLocked || !batch || reviewBatch !== batch || !reviewText) return
    let message: string
    try { await navigator.clipboard.writeText(reviewText); message = '已复制审阅简报。' }
    catch { message = '浏览器未允许复制，请选择简报正文复制。' }
    if (batchMode && batchAvailable && reviewBatch === batch && $tasks.batch === batch) reviewCopy = message
  }
  function prepareBatchReview() {
    const batch = $tasks.batch
    if (!batchAvailable || batchLocked || !batch) return
    resetReview(); reviewBatch = batch
    try { reviewText = renderBatchBrief(batch) }
    catch { reviewText = ''; reviewProblem = '简报超出单次指令容量。请减少选择后重新读取。' }
  }
  function prepareNextStep() {
    if (!turnSource || !batchAvailable || batchLocked || !write || !nextBasis) return
    nextStep = { source: turnSource, basis: nextBasis }
  }
  function handoffAllowed() {
    const lockedRead = $tasks.dispatchOpen ? !$tasks.dispatchCompare || $tasks.busy || $tasks.syncStopped : batchLocked
    return batchAvailable && !document.hidden && !lockedRead && write && !route && !routing && !routeProblem &&
      $tasks.outcome !== 'unknown' && $tasks.pending === null
  }
  async function addHandoff(kind: 'review' | 'next' | 'dispatch', target: CatalogEntry, text: string, isCurrent: () => boolean): Promise<string> {
    const batch = reviewBatch, step = nextStep, review = $tasks.dispatchReview, epoch = $tasks.contextEpoch, hash = location.hash
    const current = () => isCurrent() && handoffAllowed() && epoch === $tasks.contextEpoch && epoch === draftEpoch &&
      hash === location.hash && handoffSourceMatches(kind, batch, step, review)
    if (!current()) return '来源或当前任务视图已变化，请重新核对。'
    try {
      const detail = kind === 'dispatch' ? await tasks.verifyDispatchReview(review!, target.session_id)
        : kind === 'review' ? await tasks.verifyBatchHandoff(batch!, target.session_id)
          : await tasks.verifyTurnHandoff(step!.source, target.session_id)
      if (!current()) return ''
      if (!detail || detail.session_id !== target.session_id || detail.instance_id !== target.instance_id ||
          detail.project_binding !== target.project_binding) return '来源或目标会话已变化，请刷新后重新选择。'
      commitHandoffDraft(detail.session_id, text, epoch, kind === 'next' ? 'next' : 'review')
      return ''
    } catch (error) {
      return error instanceof Error ? error.message : '内容未加入草稿，请核对目标会话后重试。'
    }
  }
  function handoffSourceMatches(kind: 'review' | 'next' | 'dispatch', batch: Tasks['batch'], step: typeof nextStep, review: Tasks['dispatchReview']) {
    if (kind === 'dispatch') return $tasks.dispatchOpen && !!review && review === $tasks.dispatchReview && review.source === $tasks.dispatchCompare
    if (kind === 'review') return batchMode && !!batch && batch === reviewBatch && batch === $tasks.batch
    return !batchMode && !!step && step === nextStep && turnHandoffMatches($tasks, step.source)
  }
  function commitHandoffDraft(session: string, text: string, epoch: number, kind: 'review' | 'next') {
    const next = mergeDraftText(drafts.get(session), text)
    if (new TextEncoder().encode(next).length > 16384) throw Error('追加后超过单次指令容量，请先精简目标会话的原草稿。')
    try { drafts.set(session, next) }
    catch { throw Error('浏览器已保留 16 份草稿，请先保存并清空一份草稿。') }
    if (session === draftSession) prompt = next
    handedOff = { session, epoch, kind }
    nextStep = null
    open(session)
  }
  function openTaskRecord(session: string, turn = '', fromEvidence = false) {
    const tracking = $tasks.dispatchOpen, receipt = $tasks.receipt
    const observed = $tasks.cancelCheck?.released ? $tasks.cancelCheck.turn : null
    const evidenceMatch = fromEvidence && ((receipt?.id === turn && receipt.session_id === session) ||
      (observed?.turn_id === turn && observed.session_id === session))
    const listed = $tasks.dispatch?.data.some((item) => item.session_id === session && item.turn_id === turn)
    if (!batchAvailable || $tasks.busy || (fromEvidence ? !evidenceMatch || $tasks.syncStopped : tracking ? !listed : batchLocked)) return
    batchMode = false; void tasks.setDispatchOpen(false)
    if (!turn) { open(session); return }
    const target = { session, turn }, hash = taskRouteHash(target)
    if (location.hash !== hash) navigate(target, hash)
    else if (tracking) void tasks.openTarget(session, turn)
    else void applyRoute(target)
  }
  $effect(() => { tasks.setActive(active && visible && !suspended) })
  $effect(() => { if (active && visible && !suspended && !$tasks.initialized && !$tasks.busy) void tasks.refresh() })
  $effect(() => {
    if (active && route && $tasks.access?.task_access && !$tasks.busy && !routing && !suspended) {
      const target = route; route = null; routing = true
      void applyRoute(target).finally(() => { routing = false })
    }
  })
  $effect(() => {
    const id = $tasks.selectedSession, epoch = $tasks.contextEpoch
    if (id !== draftSession || epoch !== draftEpoch) {
      if (draftEpoch !== -1 && epoch !== draftEpoch) { contextChanged(); creating = false; instance = ''; lastTaskRoute = null; metadataInstance = ''; entryProblem = '' }
      drafts.context(epoch); draftEpoch = epoch; draftSession = id; prompt = drafts.get(id); draftProblem = ''
    }
    if (active && id && !route && !routing && !routeProblem && $tasks.detail?.session_id === id) {
      let current: TaskRoute | null
      try { current = parseTaskRoute(location.hash) } catch { return }
      if (lastTaskRoute && $tasks.currentTurn && (lastTaskRoute.session !== id ||
          (lastTaskRoute.turn && lastTaskRoute.turn !== $tasks.currentTurn.turn_id))) lastTaskRoute = null
      const intended = current ?? (lastTaskRoute?.epoch === epoch ? lastTaskRoute : null)
      const explicit = $tasks.turnMode === 'fixed' && intended?.session === id && intended.turn === $tasks.selectedTurn ? intended.turn : ''
      const target = taskRouteHash({ session: id, turn: explicit })
      if (location.hash === '#tasks') history.replaceState(null, '', target)
      else if (location.hash.startsWith('#tasks/') && location.hash !== target) history.pushState(null, '', target)
    }
  })
  async function applyRoute(target: TaskRoute) {
    if (target.session === $tasks.selectedSession && $tasks.detail) {
      if (!target.turn) await tasks.returnToLive()
      else if (target.turn !== $tasks.selectedTurn || $tasks.turnMode !== 'fixed' || !$tasks.currentTurn) await tasks.selectTurn(target.turn)
    } else await tasks.openTarget(target.session, target.turn)
    lastTaskRoute = $tasks.detail?.session_id === target.session && (!target.turn || $tasks.currentTurn?.turn_id === target.turn)
      ? { ...target, epoch: $tasks.contextEpoch } : null
  }
  function change(text: string) {
    try {
      drafts.set($tasks.selectedSession, text)
      if (!text && handedOff?.session === $tasks.selectedSession) handedOff = null
      prompt = text; draftProblem = ''; return true
    }
    catch { draftProblem = '草稿超过 65536 字节，或已达到 16 个会话的草稿容量；当前输入未接受。请精简，或先保存并清空其他任务的草稿。'; return false }
  }
  function appendReview(reference: DraftReference, text: string): string {
    if (!active || suspended || route || routing || routeProblem) return '任务视图已切换，请重新选择记录后起草。'
    if (consumedReferences.has(reference)) return '此引用已追加到草稿，请先核对已有内容。'
    try {
      const target = parseTaskRoute(location.hash)
      if (!target || target.session !== $tasks.selectedSession || (target.turn && target.turn !== $tasks.selectedTurn) ||
          draftSession !== $tasks.selectedSession || draftEpoch !== $tasks.contextEpoch) return '任务或草稿上下文正在切换，请重新核对后追加。'
      const next = appendReference($tasks, reference, prompt, text)
      if (!change(next)) return draftProblem
      consumedReferences.add(reference)
      return ''
    } catch (error) { return error instanceof Error ? error.message : '引用未通过校验，原草稿已保留。' }
  }
  function checkDraftTarget(target: DraftTarget) {
    if (!active || suspended || route || routing || routeProblem) throw Error('任务视图已切换，请重新选择草稿文件。')
    const current = parseTaskRoute(location.hash)
    if (!current || current.session !== $tasks.selectedSession || (current.turn && current.turn !== $tasks.selectedTurn) ||
        draftSession !== $tasks.selectedSession || draftEpoch !== $tasks.contextEpoch || !draftMatches($tasks, target)) {
      throw Error('草稿目标或权限已变化，请重新核对当前任务。')
    }
  }
  function backupDraft(target: DraftTarget) {
    checkDraftTarget(target)
    return exportDraft($tasks, prompt)
  }
  function downloadTurn(target: ExportTarget, format: ResultFormat) {
    if (!active || !visible || document.hidden || suspended || route || routing || routeProblem) {
      throw Error('任务视图已切换，请重新核对当前轮次。')
    }
    const current = parseTaskRoute(location.hash)
    if (!current || current.session !== target.session ||
        current.turn !== ($tasks.turnMode === 'fixed' ? target.turn : '') || !exportMatches($tasks, target)) {
      throw Error('轮次目标或读取权限已变化，请重新核对后下载。')
    }
    return format === 'text' ? exportTurnReport($tasks)
      : { ...exportTurnRecord($tasks), mime: 'application/json;charset=utf-8' }
  }
  function appendDraftFile(target: DraftTarget, text: string): string {
    try {
      checkDraftTarget(target)
      return commitDraftPreview(target, () => appendDraft($tasks, target, prompt, text))
    } catch (error) { return error instanceof Error ? error.message : '未能加入草稿，原稿已保留。' }
  }
  function commitDraftPreview(reference: DraftTarget | PromptReference, compose: () => string): string {
    if (consumedDrafts.has(reference)) return '这份预览已加入草稿，请先核对已有内容。'
    if (!change(compose())) return draftProblem
    consumedDrafts.add(reference)
    return ''
  }
  function reusePrompt(reference: PromptReference, text: string): string {
    try {
      checkDraftTarget(reference.target)
      const expected = taskRouteHash({ session: reference.target.session,
        turn: $tasks.turnMode === 'fixed' ? reference.turn : '' })
      if (!visible || document.hidden || location.hash !== expected ||
          $tasks.selectedTurn !== reference.turn || $tasks.currentTurn?.turn_id !== reference.turn) {
        throw Error('轮次或页面目标已变化，请重新核对当前指令。')
      }
      return commitDraftPreview(reference, () => appendPromptReuse($tasks, reference, prompt, text))
    } catch (error) { return error instanceof Error ? error.message : '未能复用指令，原草稿与预览已保留。' }
  }
  function open(id: string) {
    batchMode = false; void tasks.setDispatchOpen(false)
    const target = { session: id, turn: '' }, hash = taskRouteHash(target)
    if (location.hash === hash) void tasks.open(id); else navigate(target, hash)
  }
  async function selectTurn(id: string) {
    const target = { session: $tasks.selectedSession, turn: id }, hash = taskRouteHash(target)
    if (location.hash === hash) await tasks.selectTurn(id); else navigate(target, hash)
  }
  function navigate(target: TaskRoute, hash: string) {
    routeProblem = ''; route = target
    history.pushState(null, '', hash)
  }
  async function create(id: string, name: string) {
    await tasks.act('create', id, name)
    if ($tasks.outcome !== 'accepted') return false
    instance = id
    return true
  }
  function clearSentDraft(id: string, text: string) {
    if (!drafts.consume(id, text)) return
    if (handedOff?.session === id) handedOff = null
    if (draftSession === id) prompt = ''
  }
  async function send() {
    const id = $tasks.selectedSession, text = prompt
    await tasks.act('send', id, text)
    if ($tasks.outcome === 'accepted' && $tasks.receipt?.session_id === id) clearSentDraft(id, text)
  }
  async function retry() {
    const action = $tasks.pending
    await tasks.retry()
    if (action?.kind !== 'send' || $tasks.outcome !== 'accepted') return
    const text = JSON.parse(action.body).prompt as string
    clearSentDraft(action.target, text)
  }
  onMount(() => {
    const readRoute = () => {
      batchMode = false; void tasks.setDispatchOpen(false)
      routeProblem = ''
      try {
        route = parseTaskRoute(location.hash)
      } catch { route = null; routeProblem = '任务链接无效。请从任务列表选择已授权的任务或轮次。'; tasks.clearSelection() }
    }
    const visibility = () => { visible = !document.hidden }
    const forget = () => { readyInstance = null; metadataInstance = ''; entryProblem = ''; suspended = true; lastTaskRoute = null; tasks.forget(); drafts.clear(); prompt = ''; instance = ''; creating = false }
    const restore = (event: PageTransitionEvent) => { if (event.persisted) { forget(); suspended = false; readRoute() } }
    const warn = (event: BeforeUnloadEvent) => {
      if (drafts.hasAny() || ($tasks.busy && $tasks.pending) || $tasks.outcome === 'unknown') { event.preventDefault(); event.returnValue = '' }
    }
    readRoute(); visibility()
    window.addEventListener('hashchange', readRoute); window.addEventListener('pagehide', forget)
    window.addEventListener('pageshow', restore); window.addEventListener('beforeunload', warn)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      suspended = true; tasks.dispose(); drafts.clear()
      window.removeEventListener('hashchange', readRoute); window.removeEventListener('pagehide', forget)
      window.removeEventListener('pageshow', restore); window.removeEventListener('beforeunload', warn)
      document.removeEventListener('visibilitychange', visibility)
    }
  })
</script>

<div class="task-console" hidden={!active}>
  <div class="task-toolbar"><div><span class="live-indicator" class:connected={$tasks.watching && !$tasks.syncStopped}></span><strong>{$tasks.syncStopped ? '更新已暂停' : $tasks.refreshing ? '正在同步任务' : $tasks.watching ? '任务持续更新中' : '任务工作区'}</strong><span class="secondary-copy">最近同步 {localTime($tasks.dispatchOpen ? $tasks.dispatch?.readAt ?? null : $tasks.readAt, true)}</span></div>
    {#if !$tasks.dispatchOpen}<IrisButton size="sm" variant="outline" disabled={$tasks.busy} onclick={() => void tasks.refresh()}><IrisIcon name="refresh" size={16} />刷新任务现场</IrisButton>{/if}</div>
  {#if $tasks.problem}<div class="task-notice" role="alert">{$tasks.problem}</div>{/if}
  {#if entryProblem}<p class="task-notice" role="status">{entryProblem}</p>{/if}
  {#if draftProblem}<p class="task-notice" role="alert">{draftProblem}</p>{/if}
  {#if routeProblem}<p class="task-notice" role="alert">{routeProblem}</p>{/if}
  {#if $tasks.access?.task_access}<span class="task-access-label">{write ? '当前账号具备任务写授权' : cancel ? '当前账号可读取任务详情并请求取消轮次' : '当前账号只读任务详情'}</span>{/if}
  {#if $tasks.outcome === 'unknown' || $tasks.cancelCheck?.released}
    <TaskOperations kind="recovery" snapshot={$tasks} disabled={!active || !visible || suspended || $tasks.busy}
      verify={tasks.checkDispatchCancel} {retry} openTurn={(session, turn) => openTaskRecord(session, turn, true)} />
  {/if}
  {#if $tasks.receipt}
    {@const receipt = $tasks.receipt}
    <div class="task-receipt" role="status" aria-label="最近一次请求回执">
      <strong>最近一次请求回执</strong><span>响应当时状态：{sessionLabel(receipt.status)}。</span>
      <span>此回执保留响应当时的结果，当前执行状态请查看所选任务与轮次。</span>
      <details><summary>对应请求与目标</summary>
        <p>请求类型：{receipt.kind ? requestLabels[receipt.kind] : '未记录'}</p>
        <p>{receipt.kind === 'create' || receipt.kind === 'close' ? '请求 ID' : receipt.kind === 'send' || receipt.kind === 'cancel' ? '轮次 ID' : '请求或轮次标识'}：<code>{receipt.id}</code></p>
        <p>会话：<code>{receipt.session_id || '响应当时尚未提供'}</code></p>
        <p>原请求目标：{receipt.kind === 'create' ? '实例' : receipt.kind === 'cancel' ? '轮次' : receipt.kind ? '会话' : '类型未记录'} <code>{receipt.target || '未记录'}</code></p>
      </details>
      {#if (receipt.kind === 'send' || receipt.kind === 'cancel') && $tasks.access?.task_access}
        <IrisButton size="sm" variant="outline" disabled={!batchAvailable || ($tasks.dispatchOpen ? $tasks.busy || $tasks.syncStopped : batchLocked)}
          onclick={() => openTaskRecord(receipt.session_id, receipt.id, true)}>查看请求轮次</IrisButton>
      {/if}
    </div>
  {/if}
  {#if prompt && handedOff?.session === $tasks.selectedSession && $tasks.detail?.session_id === handedOff?.session && batchAvailable}
    <p role="status" class="task-notice">{handedOff.kind === 'review' ? '已加入审阅草稿。核对内容后，可点击「发送指令」开始审阅。' : '已加入下一步草稿。核对内容后，可点击「发送指令」。'}</p>
  {/if}
  {#if $tasks.access && !$tasks.access.task_access}
    <section class="records-panel hub-metadata-tasks" aria-label="Hub 会话元数据" aria-busy={$tasks.busy || $tasks.refreshing}>
      <div class="metadata-heading"><div><span class="section-eyebrow">HUB / 已授权会话</span><h2>已有 Hub 会话</h2></div><IrisBadge tone="neutral" variant="outline">仅查看元数据</IrisBadge></div>
      <p>当前账号可以查看以下会话的名称、所属项目、实例及会话状态。指令、轮次回复、执行事件和任务控制尚未开放。</p>
      {#if route}<p class="task-access-note" role="status">当前链接指向任务详情，但当前权限仅能查看会话元数据，无法打开指令或轮次。此列表不证明链接目标已获授权或存在。</p>{/if}
      <div class="metadata-local-entry"><strong>查看本机已有任务</strong><p>在目标项目目录运行 <code>abr web</code>，查看已接入的 abr CLI、流水线和 Campaign 运行账本。独立 TUI 或供应商原生历史仍需显式接入；本机任务中心与此 Hub 会话目录分别鉴权。</p></div>
      {#if metadataInstance}<p role="status">当前实例：{metadataInstance} · 以下仅为当前已读取窗口中的会话元数据。</p>
        <IrisButton size="sm" variant="outline" onclick={() => metadataInstance = ''}>查看全部授权会话</IrisButton>{/if}
      <SessionList rows={metadataRows} available={true} metadata={true} id="hub-task-metadata-sessions" />
      <p class="window-footnote">来源：Hub 授权元数据 API · 当前窗口最多 100 条 · 本次筛选显示 {metadataRows.length} / 已读取 {$tasks.sessions.length} 条{$tasks.busy || $tasks.refreshing ? ' · 正在更新' : ''}。会话状态不代表最新执行结果或目标验收。</p>
    </section>
  {:else}
  {#if $tasks.access?.task_access}
    <nav class="task-history-navigation" aria-label="任务与历史">
      <IrisButton size="sm" variant="outline" disabled={locked} aria-pressed={$tasks.catalogQuery.state === 'all'} onclick={() => browseTasks('all')}>全部任务</IrisButton>
      <IrisButton size="sm" variant="outline" disabled={locked} aria-pressed={$tasks.catalogQuery.state === 'active'} onclick={() => browseTasks('active')}>当前任务</IrisButton>
      <IrisButton size="sm" variant="outline" disabled={locked} aria-pressed={$tasks.catalogQuery.state === 'history'} onclick={() => browseTasks('history')}>历史任务</IrisButton>
      <IrisButton size="sm" variant="outline" disabled={!batchAvailable || locked} aria-pressed={batchMode} onclick={() => { void tasks.setDispatchOpen(false); batchMode = !batchMode }}>批量观察</IrisButton>
      <IrisButton size="sm" variant="outline" disabled={!batchAvailable || $tasks.busy} aria-pressed={$tasks.dispatchOpen} onclick={toggleDispatch}>指令追踪</IrisButton>
    </nav>
    {#if $tasks.catalogQuery.state === 'history'}<p class="task-access-note" role="status">历史任务包含已记录完成、失败、取消、中断、失联或关闭的会话；活动任务优先归入当前任务。点击任务可查看轮次记录，记录状态不代表目标验收。</p>{/if}
  {/if}
  {#if creating && $tasks.access?.task_access}<TaskCreate instances={$tasks.instances} initial={$tasks.catalogQuery.instance_id || instance} disabled={locked} writable={write} {create} dismiss={() => creating = false} />{/if}
  {#if $tasks.dispatchOpen && active && visible && !suspended}
    <TaskOperations kind="dispatch" snapshot={$tasks} disabled={$tasks.busy || !$tasks.access?.task_access}
      search={tasks.dispatchSearch} navigate={tasks.dispatchNavigate} refresh={tasks.dispatchRefresh} openTurn={openTaskRecord}
      toggleTurn={tasks.toggleDispatchTurn} clearComparison={tasks.clearDispatchComparison} compareTurns={tasks.compareDispatchTurns}
      cancelTurn={tasks.cancelDispatchTurn} prepareReview={tasks.prepareDispatchReview} addReview={(target, text, current) => addHandoff('dispatch', target, text, current)} />
  {:else}
  <div class="task-layout">{#key $tasks.contextEpoch}<TaskList rows={$tasks.catalog?.data ?? []} instances={$tasks.instances} selected={$tasks.selectedSession}
    query={$tasks.catalogQuery} page={$tasks.catalogPage} hasNext={!!$tasks.catalog?.next_cursor} hasPrevious={$tasks.catalogTrail.length > 0}
    disabled={$tasks.busy} refreshing={$tasks.refreshing} readable={$tasks.access?.task_access ?? false}
    observe={batchMode} batchSelection={$tasks.batchSelection} toggleBatch={tasks.toggleBatch}
    chooseQuery={tasks.catalogSearch} navigate={tasks.catalogNavigate} {open} create={() => { batchMode = false; creating = true }} />{/key}
    {#if batchMode && batchAvailable}
      <section class="task-detail-panel task-batch" aria-label="批量观察工作区" aria-busy={batchLoading}>
        <header class="recap-heading"><div><h2>批量观察任务产出</h2>
          <p>勾选本页最多 {BATCH_TASKS} 个任务，集中查看各自最近一轮的回复。</p></div>
          <div class="batch-actions"><IrisButton size="sm" disabled={batchLocked || batchLoading || !$tasks.batchSelection.length}
            onclick={() => void readBatch()}>读取所选任务产出</IrisButton>
            <IrisButton size="sm" variant="outline" disabled={$tasks.busy || !$tasks.batchSelection.length} onclick={tasks.clearBatch}>清空选择</IrisButton></div></header>
        <p class="secondary-copy" role="status">已选 {$tasks.batchSelection.length} / {BATCH_TASKS} 个任务{batchLoading ? ' · 正在读取' : ''}</p>
        {#if $tasks.batch}
          <div class="batch-snapshot"><p class="secondary-copy">读取于 {localTime($tasks.batch.readAt, true)} · 再次读取可查看更新。执行状态来自 Hub 记录，目标验收待核对。</p>
            <IrisButton size="sm" variant="outline" disabled={batchLocked} onclick={prepareBatchReview}>准备 Agent 审阅</IrisButton></div>
          {#if reviewBatch === $tasks.batch}
            {#if reviewProblem}<p class="task-notice" role="alert">{reviewProblem}</p>{/if}
            {#if reviewText}
              <label class="task-field batch-review" for="batch-review-brief">Agent 审阅简报
                <textarea id="batch-review-brief" aria-describedby="batch-review-scope" readonly value={reviewText} rows="8" spellcheck={false}></textarea>
              </label>
              <div class="batch-actions"><p id="batch-review-scope" class="secondary-copy">确认需要共享的内容后再复制。</p>
                <IrisButton size="sm" variant="outline" disabled={batchLocked} onclick={() => void copyBatchReview()}>复制简报</IrisButton></div>
              {#if reviewCopy}<p class="copy-feedback" role="status">{reviewCopy}</p>{/if}
              {#if write}
                {#key reviewBatch}<TaskHandoff kind="review" targets={reviewTargets} basis={reviewText}
                  locked={batchLocked || $tasks.outcome === 'unknown'}
                  commit={(target, text, current) => addHandoff('review', target, text, current)} />{/key}
              {/if}
            {/if}
          {/if}
          <div class="batch-outputs">
            {#each $tasks.batch.rows as { session, latest } (session.session_id)}
              <section class="batch-output" aria-label={`任务产出 ${session.name || session.session_id}`}>
                <header class="batch-output-heading">
                  <div><h3>{session.name || session.session_id}</h3>
                    <p class="record-meta">{session.project_id || session.instance_id} · {session.session_id}</p></div>
                  {#if write && session.status !== 'closed'}<IrisButton size="sm" variant="outline"
                    disabled={batchLocked} onclick={() => openTaskRecord(session.session_id)}>调整下一步</IrisButton>{/if}
                </header>
                {#if latest}
                  <TaskRecapRound row={latest} locked={batchLocked} batch scope={JSON.stringify([$tasks.contextEpoch, session.session_id, latest.turn.turn_id])}
                    open={async (turn) => openTaskRecord(session.session_id, turn)} />
                {:else}<p class="recap-no-reply">此任务尚无已记录的轮次。</p>{/if}
              </section>
            {/each}
          </div>
        {:else if !batchLoading}<p class="batch-empty secondary-copy">从任务列表勾选后，读取所选任务产出。</p>{/if}
      </section>
    {:else if active && !suspended && !routeProblem && !route && !routing}
      {#snippet followUpAction()}
        {#if write && batchAvailable && (stepVisible || (turnSource && nextBasis))}
          <div class="next-handoff-trigger">
            <IrisButton size="sm" variant="outline" disabled={batchLocked || $tasks.outcome === 'unknown'}
              onclick={() => { if (nextStep) nextStep = null; else prepareNextStep() }}>
              {nextStep ? '关闭下一步草稿设置' : '根据本轮起草下一步'}
            </IrisButton>
          </div>
          {#if nextStep && stepVisible}
            {#key nextStep}<TaskHandoff kind="next" targets={nextTargets} basis={nextStep.basis}
              locked={batchLocked || $tasks.outcome === 'unknown'}
              commit={(target, text, current) => addHandoff('next', target, text, current)} />{/key}
          {/if}
        {/if}
      {/snippet}
      <TaskDetail {followUpAction} snapshot={$tasks} {prompt} {write} {cancel} {close} {change} {send} act={tasks.act} {selectTurn}
      turnSearch={tasks.turnSearch} turnNavigate={tasks.turnNavigate} recapRead={tasks.recapRead} loadEvents={tasks.loadEvents} {appendReview} {backupDraft} {appendDraftFile} {downloadTurn} {reusePrompt} />
    {:else if active && !routeProblem}<section class="task-detail-panel task-welcome" aria-label="正在切换任务视图"><p role="status">正在切换任务视图，旧内容已关闭。等待当前请求结束并重新核对访问权限。</p></section>{/if}</div>
  <details class="request-history"><summary>创建与关闭请求记录</summary><TaskOperations operations={$tasks.operations} disabled={$tasks.busy || !$tasks.access?.task_access} history={tasks.history} open={tasks.open} /></details>
  {/if}
  {/if}
</div>

<style>
  .task-history-navigation { display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0; }
  .hub-metadata-tasks { padding: 24px; overflow: hidden; }
  .metadata-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
  .metadata-heading h2 { margin: 4px 0 12px; }
  .hub-metadata-tasks p { line-height: 1.7; overflow-wrap: anywhere; }
  .metadata-local-entry { margin: 18px 0; padding: 16px; background: var(--iris-surface); border-radius: 10px; }
  .metadata-local-entry p { margin: 6px 0 0; }
  .metadata-local-entry code { overflow-wrap: anywhere; }
  @media (max-width: 600px) { .hub-metadata-tasks { padding: 16px; } }
</style>
