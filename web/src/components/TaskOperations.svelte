<script lang="ts">
  import { IrisButton } from '../lib/iris'
  import { BATCH_TASKS, type DispatchCompare } from '../lib/task-recap'
  import { renderDispatchBrief } from '../lib/task-report'
  import type { CatalogEntry } from '../lib/task-catalog'
  import TaskHandoff from './TaskHandoff.svelte'
  import TaskRecapRound from './TaskRecapRound.svelte'
  import '../recap.css'
  import { localTime, sessionLabel } from '../lib/presentation'
  import type { Operations } from '../lib/task-models'
  import { cancellableDispatchTurn, type DispatchCancelTarget, type DispatchQuery } from '../lib/task-history'
  import type { Tasks } from '../lib/task-state'

  type Requests = { kind?: 'requests'; operations: Operations | null; disabled: boolean;
    history: (before?: string) => Promise<void>; open: (id: string) => Promise<void> }
  type Dispatch = { kind: 'dispatch'; snapshot: Tasks; disabled: boolean; search: (query: DispatchQuery) => Promise<void>;
    navigate: (direction: 'latest' | 'newer' | 'older') => Promise<void>; refresh: () => Promise<void>;
    openTurn: (session: string, turn: string) => void; toggleTurn: (turn: string) => void;
    clearComparison: () => void; compareTurns: () => Promise<void>;
    prepareReview: (source: DispatchCompare, query?: string) => Promise<void>;
    addReview: (target: CatalogEntry, text: string, current: () => boolean) => Promise<string>;
    cancelTurn: (target: DispatchCancelTarget) => Promise<void> }
  type Recovery = { kind: 'recovery'; snapshot: Tasks; disabled: boolean; verify: () => Promise<void>;
    retry: () => Promise<void>; openTurn: (session: string, turn: string) => void }
  let props: Requests | Dispatch | Recovery = $props()
  type CancelConfirmation = { target: DispatchCancelTarget; query: Tasks['dispatchQuery'];
    position: Tasks['dispatchPosition']; epoch: number }
  let cancelConfirmation = $state.raw<CancelConfirmation | null>(null), confirmedCancel = $state(false)
  const cancelRow = $derived(props.kind === 'dispatch' && cancelConfirmation &&
    props.snapshot.contextEpoch === cancelConfirmation.epoch && props.snapshot.dispatchQuery === cancelConfirmation.query &&
    props.snapshot.dispatchPosition === cancelConfirmation.position
    ? cancellableDispatchTurn(props.snapshot, cancelConfirmation.target) : null)
  $effect(() => { if (cancelConfirmation && !cancelRow) closeCancel() })
  function closeCancel() {
    cancelConfirmation = null; confirmedCancel = false
  }
  function prepareCancel(snapshot: Tasks, target: DispatchCancelTarget) {
    if (document.hidden || !cancellableDispatchTurn(snapshot, target)) return
    cancelConfirmation = { target, query: snapshot.dispatchQuery, position: snapshot.dispatchPosition, epoch: snapshot.contextEpoch }
    confirmedCancel = false
  }
  function submitCancel() {
    if (props.kind !== 'dispatch' || document.hidden || !confirmedCancel || !cancelRow) return
    const turn = cancelRow
    closeCancel()
    void props.cancelTurn(turn)
  }
  let comparing = $state(false), reviewing = $state(false)
  let preview = $state.raw<{ source: DispatchCompare; text: string } | null>(null)
  let reviewIssue = $state(''), copyStatus = $state(''), reviewSearch = $state('')
  $effect(() => {
    if (props.kind !== 'dispatch' || !props.snapshot.dispatchOpen || preview?.source !== props.snapshot.dispatchCompare) {
      preview = null; reviewIssue = ''; reviewSearch = ''; copyStatus = ''
    }
  })
  async function loadReviewers(source: DispatchCompare, query: string, read: Dispatch['prepareReview']) {
    if (reviewing || preview?.source !== source) return
    reviewing = true
    try { await read(source, query) }
    finally { reviewing = false }
  }
  function showReview(source: DispatchCompare, read: Dispatch['prepareReview'], writable: boolean) {
    if (preview?.source === source) return
    try { preview = { source, text: renderDispatchBrief(source) } }
    catch { reviewIssue = '简报超出单次指令容量，请减少选择后重新读取。'; return }
    if (writable) void loadReviewers(source, '', read)
  }
  async function copyReview(source: DispatchCompare) {
    const current = preview
    if (current?.source !== source || document.hidden || props.kind !== 'dispatch' ||
        props.snapshot.dispatchCompare !== source || !props.snapshot.access?.task_access) return
    let status: string
    try { await navigator.clipboard.writeText(current.text); status = '已复制对照简报。' }
    catch { status = '浏览器未允许复制，请选择简报正文复制。' }
    if (current === preview) copyStatus = status
  }
  async function readComparison(read: () => Promise<void>) {
    if (comparing) return
    comparing = true
    try { await read() }
    finally { comparing = false }
  }
  const filters: { value: DispatchQuery['state']; label: string }[] = [
    { value: 'all', label: '全部状态' }, { value: 'active', label: '进行中' },
    { value: 'attention', label: '需处理' }, { value: 'completed', label: '已完成' },
  ]
</script>

{#if props.kind === 'recovery'}
  {@const { snapshot, disabled, verify, retry, openTurn } = props}
  {@const { pending, cancelCheck, outcome } = snapshot}
  {#if outcome === 'unknown'}
    <div class="task-notice uncertain-request" role="alert">
      <strong>提交结果未知，需要先核对</strong>
      {#if pending?.dispatchCancel}
        {@const target = pending.dispatchCancel}
        <p>新的写操作已暂停。可先读取原轮次状态，核对终态后继续安排任务。</p>
        <p class="record-meta">实例 {target.instance_id} · 会话 {target.session_id} · 轮次 {target.turn_id}</p>
        {#if snapshot.access?.task_access && !snapshot.access.instance_scope}
          <p>当前 Hub 尚未提供原轮次核对所需的授权信息。</p>
        {/if}
        {#if cancelCheck}
          <p>Hub 记录的状态为「{sessionLabel(cancelCheck.turn.state)}」，核对于 {localTime(cancelCheck.readAt, true)}。</p>
          {#if cancelCheck.turn.state === 'lost'}<p>执行端失联，仍需核对原轮次现场。</p>{/if}
        {/if}
      {:else}
        <p>请求可能已执行。新的写操作已暂停，请先查看任务和请求记录，避免重复执行。</p>
      {/if}
      {#if pending}
        <details><summary>请求核对信息</summary><code>{pending.key}</code></details>
        <div class="batch-actions">
          {#if pending.dispatchCancel}
            <IrisButton disabled={disabled || !snapshot.access?.instance_scope} onclick={() => void verify()}>核对原轮次状态</IrisButton>
          {/if}
          <IrisButton variant="outline" {disabled} onclick={() => void retry()}>用原目标、原内容和原 key 核对重试</IrisButton>
        </div>
      {/if}
    </div>
  {:else if cancelCheck?.released}
    {@const turn = cancelCheck.turn}
    <div class="task-receipt" role="status" aria-label="原轮次状态核对">
      <strong>已恢复任务操作</strong>
      <span>Hub 记录的状态为「{sessionLabel(turn.state)}」，核对于 {localTime(cancelCheck.readAt, true)}。</span>
      <span>取消请求的回执仍未知。已产生的改动需另行核对。</span>
      <details><summary>原轮次信息</summary>
        <p>实例 <code>{turn.instance_id}</code></p><p>会话 <code>{turn.session_id}</code></p><p>轮次 <code>{turn.turn_id}</code></p>
      </details>
      <IrisButton size="sm" variant="outline" disabled={disabled || snapshot.syncStopped || !snapshot.access?.task_access}
        onclick={() => openTurn(turn.session_id, turn.turn_id)}>查看原轮次</IrisButton>
    </div>
  {/if}
{:else if props.kind === 'dispatch'}
  {@const { snapshot, disabled, search, navigate, refresh, openTurn, toggleTurn, clearComparison, compareTurns, prepareReview, addReview } = props}
  {@const { dispatch, dispatchQuery, dispatchIndex, dispatchTrail, dispatchSelection, dispatchCompare, dispatchReview, instances } = snapshot}
  {@const canReview = !!snapshot.access?.scopes.includes('agent.sessions:write') && snapshot.outcome !== 'unknown'}
  <section class="records-panel dispatch-history" aria-label="指令追踪" aria-busy={snapshot.busy || snapshot.refreshing}>
    <header class="records-heading">
      <div><h2>指令追踪</h2><p class="secondary-copy">查找 Hub 已受理的轮次，按提交时间从新到旧排列。</p></div>
      <IrisButton size="sm" variant="outline" {disabled} onclick={() => void refresh()}>刷新指令记录</IrisButton>
    </header>
    <div class="dispatch-filters">
      <label class="task-field" for="dispatch-instance">执行实例
        <select id="dispatch-instance" aria-label="执行实例" value={dispatchQuery.instance_id} {disabled}
          onchange={(event) => void search({ ...dispatchQuery, instance_id: event.currentTarget.value })}>
          <option value="">全部授权实例</option>
          {#each instances as instance (instance.instance_id)}
            <option value={instance.instance_id}>{instance.name || instance.project_id || instance.instance_id}</option>
          {/each}
        </select>
      </label>
      <label class="task-field" for="dispatch-state">指令状态
        <select id="dispatch-state" aria-label="指令状态" value={dispatchQuery.state} {disabled}
          onchange={(event) => void search({ ...dispatchQuery, state: event.currentTarget.value as DispatchQuery['state'] })}>
          {#each filters as filter (filter.value)}<option value={filter.value}>{filter.label}</option>{/each}
        </select>
      </label>
    </div>
    {#if dispatch}
      <section class="dispatch-compare" aria-label="轮次回复对照" aria-busy={comparing}>
        <div class="dispatch-compare-controls">
          <p class="secondary-copy" role="status">已选 {dispatchSelection.length} / {BATCH_TASKS} 轮{comparing ? ' · 正在读取回复' : ''}</p>
          <div class="batch-actions">
            <IrisButton size="sm" disabled={disabled || comparing || !dispatchSelection.length}
              onclick={() => void readComparison(compareTurns)}>对照所选轮次</IrisButton>
            <IrisButton size="sm" variant="outline" disabled={disabled || !dispatchSelection.length}
              onclick={clearComparison}>清空轮次选择</IrisButton>
          </div>
        </div>
        {#if dispatchCompare}
          <div class="dispatch-compare-controls">
            <p class="secondary-copy">回复读取于 {localTime(dispatchCompare.readAt, true)}。再次点击「对照所选轮次」可更新回复。</p>
            <IrisButton size="sm" variant="outline" disabled={disabled || reviewing || preview?.source === dispatchCompare}
              onclick={() => showReview(dispatchCompare, prepareReview, canReview)}>准备对照审阅</IrisButton>
          </div>
          {#if reviewIssue}<p class="task-notice" role="alert">{reviewIssue}</p>{/if}
          {#if preview?.source === dispatchCompare}
            <section class="dispatch-review" aria-label="对照审阅" aria-busy={reviewing}>
              <label class="task-field" for="dispatch-review-brief">对照审阅简报
                <textarea id="dispatch-review-brief" aria-label="对照审阅简报" readonly rows="7" value={preview.text} spellcheck={false}></textarea>
              </label>
              <IrisButton size="sm" variant="outline" {disabled} onclick={() => void copyReview(dispatchCompare)}>复制对照简报</IrisButton>
              {#if copyStatus}<p class="copy-feedback" role="status">{copyStatus}</p>{/if}
              {#if canReview}
                <form class="dispatch-review-search" role="search" aria-label="审阅会话查找" onsubmit={(event) => {
                  event.preventDefault(); void loadReviewers(dispatchCompare, reviewSearch, prepareReview)
                }}>
                  <label class="task-field" for="dispatch-review-search">搜索审阅会话
                    <input id="dispatch-review-search" type="search" aria-label="搜索审阅会话" placeholder="名称、项目或会话 ID"
                      bind:value={reviewSearch} maxlength="128" disabled={disabled || reviewing} />
                  </label>
                  <IrisButton type="submit" size="sm" variant="outline" disabled={disabled || reviewing}>搜索审阅会话</IrisButton>
                </form>
                {#if reviewing}<p class="secondary-copy" role="status">正在核对审阅会话…</p>
                {:else if dispatchReview?.source === dispatchCompare}
                  {#if dispatchReview.reason}<p class="secondary-copy">{dispatchReview.reason}</p>{/if}
                  {#if dispatchReview.hasMore}<p class="secondary-copy">本次只读取查询的前 20 条会话，请用名称或会话 ID 缩小范围。</p>{/if}
                  {#if dispatchReview.targets.length}
                    {#key dispatchReview}<TaskHandoff kind="review" targets={dispatchReview.targets} basis={preview.text}
                      locked={disabled || reviewing} commit={addReview} />{/key}
                  {:else if !dispatchReview.reason}
                    <p class="secondary-copy">没有匹配的在线审阅会话，请调整搜索条件。</p>
                  {/if}
                {/if}
              {/if}
            </section>
          {/if}
          <div class="batch-outputs">
            {#each dispatchCompare.rows as { entry, record } (entry.turn_id)}
              <div class="batch-output">
                <h3>{entry.name || entry.session_id}</h3>
                <p class="record-meta">{entry.project_id || entry.instance_id} · 会话 {entry.session_id}</p>
                <TaskRecapRound row={record} locked={disabled} compare
                  scope={JSON.stringify([snapshot.contextEpoch, entry.session_id, entry.turn_id])}
                  open={async (turn) => openTurn(entry.session_id, turn)} />
              </div>
            {/each}
          </div>
        {:else if !comparing}
          <p class="secondary-copy">勾选本页轮次后读取回复。同一会话的不同轮次也可以一起对照。</p>
        {/if}
      </section>
      <p class="dispatch-position secondary-copy" role="status">第 {dispatchIndex} 页 · 本页 {dispatch.data.length} 条 · 更新于 {localTime(dispatch.readAt, true)}</p>
      <ul class="task-operations" aria-label="已受理的指令轮次">
        {#each dispatch.data as item (item.turn_id)}
          <li aria-label={`指令轮次 ${item.turn_id}`}>
            <div><strong>{item.name || item.session_id}</strong>
              <span class="record-meta">{item.project_id || item.instance_id} · {item.instance_id}</span>
              <span class="record-meta dispatch-times">提交 {localTime(item.created_at)} · 状态更新 {localTime(item.updated_at)}</span>
              <code class="record-meta">会话 {item.session_id} · 轮次 {item.turn_id}</code>
            </div>
            <div class="dispatch-row-actions">
              <label class="dispatch-pick">
                <input type="checkbox" aria-label={`加入对照 ${item.turn_id}`}
                  checked={dispatchSelection.includes(item.turn_id)} onchange={() => toggleTurn(item.turn_id)}
                  disabled={disabled || (dispatchSelection.length >= BATCH_TASKS && !dispatchSelection.includes(item.turn_id))} />
                对照
              </label>
              <span class="session-status" data-state={item.state}>{sessionLabel(item.state)}</span>
              <IrisButton size="sm" variant="outline" {disabled} onclick={() => openTurn(item.session_id, item.turn_id)}>查看轮次</IrisButton>
              {#if cancellableDispatchTurn(snapshot, item)}
                <IrisButton size="sm" variant="outline" {disabled} onclick={() => prepareCancel(snapshot, item)}>准备取消</IrisButton>
              {/if}
            </div>
            {#if cancelRow?.turn_id === item.turn_id}
              <section class="dispatch-cancel" aria-label="确认取消轮次">
                <h3>取消指定轮次</h3>
                <p class="record-meta">项目 {cancelRow.project_id || "未记录"} · 实例 {cancelRow.instance_id}</p>
                <p class="record-meta">会话 {cancelRow.session_id} · 轮次 {cancelRow.turn_id}</p>
                <p class="secondary-copy">排队轮次可由 Hub 取消。执行中轮次需等待执行端确认终态，已经产生的改动需要另行核对。</p>
                <label class="confirm-operation"><input type="checkbox" bind:checked={confirmedCancel} {disabled} /> 确认取消此轮次</label>
                <div class="batch-actions">
                  <IrisButton size="sm" disabled={disabled || !confirmedCancel} onclick={submitCancel}>请求取消此轮次</IrisButton>
                  <IrisButton size="sm" variant="outline" onclick={closeCancel}>返回指令列表</IrisButton>
                </div>
              </section>
            {/if}
          </li>
        {:else}<li>当前筛选没有已受理的轮次。</li>{/each}
      </ul>
      <nav class="dispatch-pagination" aria-label="指令记录分页">
        <IrisButton size="sm" variant="outline" disabled={disabled || dispatchIndex === 1} onclick={() => void navigate('latest')}>最新指令</IrisButton>
        <IrisButton size="sm" variant="outline" disabled={disabled || !dispatchTrail.length} onclick={() => void navigate('newer')}>较新指令</IrisButton>
        <IrisButton size="sm" variant="outline" disabled={disabled || !dispatch.next_cursor} onclick={() => void navigate('older')}>更早指令</IrisButton>
      </nav>
    {:else}
      <p class="task-content secondary-copy">{snapshot.busy || snapshot.refreshing ? '正在读取指令记录…' : '指令记录尚未读取，请刷新后重试。'}</p>
    {/if}
  </section>
{:else}
  {@const { operations, disabled, history, open } = props}
  <section class="records-panel" aria-labelledby="task-operations-title">
    <div class="records-heading"><div><span class="section-eyebrow">DURABLE REQUESTS</span><h2 id="task-operations-title">创建 / 关闭请求记录</h2></div>
      <IrisButton size="sm" variant="outline" {disabled} onclick={() => void history()}>刷新请求记录</IrisButton></div>
    <p class="task-content secondary-copy">来自 Hub 持久账本，覆盖当前授权实例，每页 20 条。响应丢失可先在此核对；当前页未找到不证明请求未受理，不会自动重发。</p>
    {#if operations}
      <ul class="task-operations">
        {#each operations.data as item (`${item.operation}:${item.request_id}`)}
          <li><div><strong>{item.operation === 'create' ? '创建' : '关闭'} · {item.name || item.session_id}</strong>
            <span class="record-meta">实例 {item.instance_id} · {sessionLabel(item.status)}</span><span class="record-meta">请求 {item.request_id}</span></div>
            <IrisButton size="sm" variant="outline" disabled={disabled || !item.session_id} onclick={() => void open(item.session_id)}>打开对应会话</IrisButton></li>
        {:else}<li>当前页没有创建或关闭请求。</li>{/each}
      </ul>
      {#if operations.next_cursor}<div class="task-content"><IrisButton size="sm" variant="outline" {disabled} onclick={() => void history(operations!.next_cursor)}>查看更早请求</IrisButton></div>{/if}
    {:else}<p class="task-content secondary-copy">请求记录未读取，或当前只有元数据读取权限。</p>{/if}
  </section>
{/if}
