<script lang="ts">
  import { onDestroy } from 'svelte'
  import { IrisButton } from '../lib/iris'
  import type { CatalogEntry } from '../lib/task-catalog'

  let { kind, targets, locked, basis, commit }: {
    kind: 'review' | 'next'; targets: CatalogEntry[]; locked: boolean; basis: string;
    commit: (target: CatalogEntry, text: string, isCurrent: () => boolean) => Promise<string>
  } = $props()

  const decisionFields = [
    { id: 'goal', label: '下一步目标' },
    { id: 'scope', label: '允许修改的范围' },
    { id: 'acceptance', label: '验收要求' },
  ] as const
  const uid = $props.id()
  const next = $derived(kind === 'next')
  const targetLabel = $derived(next ? '接手任务' : '审阅会话')
  let session = $state(''), confirmed = $state(false), working = $state(false), problem = $state('')
  let decision = $state({ goal: '', scope: '', acceptance: '' })
  let alive = true
  const destination = $derived(targets.find((target) => target.session_id === session))
  const ready = $derived(!locked && !!destination && confirmed && (!next || decisionFields.every(({ id }) => decision[id].trim())))
  onDestroy(() => { alive = false })

  $effect(() => {
    if (session && !destination) { session = ''; confirmed = false }
  })
  function freshText() {
    if (!next) return basis
    const instruction = decisionFields.map(({ id, label }) => `${label}\n${decision[id].trim()}`).join('\n\n')
    return `${instruction}\n\n${basis}`
  }
  async function submit(event: SubmitEvent) {
    event.preventDefault()
    const target = destination
    if (!ready || !target || working || document.hidden) return
    const text = freshText()
    const isCurrent = () => alive && !document.hidden && !!ready &&
      destination?.session_id === target.session_id && destination?.instance_id === target.instance_id &&
      destination?.project_binding === target.project_binding && freshText() === text
    working = true; problem = ''
    try {
      const feedback = await commit(target, text, isCurrent)
      if (isCurrent()) problem = feedback
    } finally { working = false }
  }
</script>

<section class="task-handoff" aria-label={next ? '起草下一步' : '交接审阅简报'}>
  <form onsubmit={submit} aria-busy={working}>
    {#if next}
      <h3>起草下一步</h3>
      <label for={uid + '-basis'} class="task-field">本轮回复引用
        <textarea id={uid + '-basis'} aria-label="本轮回复引用" readonly rows="5" value={basis}></textarea>
      </label>
      {#each decisionFields as field (field.id)}
        <label class="task-field" for={uid + '-' + field.id}>{field.label}
          <textarea id={uid + '-' + field.id} aria-label={field.label} bind:value={decision[field.id]} rows="2" maxlength="1024"
            required disabled={locked || working}></textarea>
        </label>
      {/each}
    {/if}
    <label class="task-field" for={uid + '-destination'}>{targetLabel}
      <select id={uid + '-destination'} aria-label={targetLabel} value={session} disabled={locked || working || !targets.length}
        onchange={(event) => { session = event.currentTarget.value; confirmed = false; problem = '' }}>
        <option value="">选择同实例的会话</option>
        {#each targets as target (target.session_id)}
          <option value={target.session_id}>{target.name || target.session_id} · {target.session_id}</option>
        {/each}
      </select>
    </label>
    {#if destination}
      <p class="secondary-copy">{destination.project_id} · {destination.instance_id} · {destination.session_id}</p>
      <p class="secondary-copy">{next ? '下一步将追加到该任务的原草稿。核对后可发送。' : '简报将追加到该会话的原草稿。发送后，Agent 按该实例的工具权限执行。'}</p>
    {/if}
    {#if targets.length}
      <label class="confirm-operation"><input type="checkbox" bind:checked={confirmed} disabled={!destination || working} />
        {next ? '确认将下一步加入所选任务的草稿' : '确认将简报加入所选会话的草稿'}</label>
      <IrisButton type="submit" size="sm" variant="outline" disabled={!ready || working}>
        {working ? '正在核对会话' : next ? '加入下一步草稿' : '加入审阅草稿'}
      </IrisButton>
    {:else}
      <p class="secondary-copy">{next ? '请选择当前任务列表中同一项目、同一实例的在线会话。' : '在 Web 交接需要同一项目、同一实例中的在线审阅会话。可继续复制简报。'}</p>
    {/if}
    {#if problem}<p class="task-notice" role="alert">{problem}</p>{/if}
  </form>
</section>
