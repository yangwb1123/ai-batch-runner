<script lang="ts">
  import { IrisButton, IrisCard, IrisIcon } from '../lib/iris'
  import { problems, localTime } from '../lib/presentation'
  import type { Snapshot } from '../lib/workspace'
  let { snapshot, refresh }: { snapshot: Snapshot; refresh: () => void } = $props()
  const ready = $derived(snapshot.phase === 'ready')
  const loading = $derived(snapshot.phase === 'loading' || snapshot.phase === 'idle')
  const problem = $derived(snapshot.problem ? problems[snapshot.problem] : null)
  const empty = $derived(ready && !snapshot.instances.length && !snapshot.sessions.length)
</script>

<section class="read-state" aria-labelledby="read-title" aria-busy={loading}>
  <IrisCard variant="outline" padding="none" style={undefined} header={undefined} footer={undefined}>
    <div class="read-state-row">
      <div class="read-state-icon" class:ready aria-hidden="true">
        <IrisIcon name={ready ? 'shield' : 'info'} size={19} />
      </div>
      <div class="read-state-copy">
        <h2 id="read-title">{problem?.title ?? (empty ? '登录已验证，暂无 Hub 记录' : ready ? 'Hub 读取正常' : '正在读取 Hub…')}</h2>
        <p id="notice" role="status" aria-live="polite">{problem?.detail ?? (ready
          ? `已读取授权窗口：实例 ${snapshot.instances.length}，会话 ${snapshot.sessions.length}。${empty ? ' 请确认 Gateway 已登记且在授权范围内。' : ''}`
          : '正在核验权限并读取实例与会话。')}</p>
      </div>
      <div class="read-state-actions">
        {#if ready && snapshot.readAt !== null}
          <span class="read-time">更新于 {localTime(snapshot.readAt, true)}</span>
        {/if}
        {#if snapshot.problem === 'login'}
          <a class="text-link" href="#account">前往 Snaplink 登录 <IrisIcon name="arrow-right" size={14} /></a>
        {:else}
          <IrisButton variant="outline" size="sm" onclick={refresh} loading={loading}>
            {#snippet leading()}<IrisIcon name="refresh" size={15} />{/snippet}
            {ready ? '刷新授权窗口' : '重新读取'}
          </IrisButton>
        {/if}
      </div>
    </div>
  </IrisCard>
</section>
