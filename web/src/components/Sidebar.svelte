<script lang="ts">
  import { IrisIcon } from '../lib/iris'
  let { view, select }: { view: string; select: (view: 'overview' | 'instances' | 'sessions' | 'tasks' | 'local-tasks') => void } = $props()
  const groups = [
    { name: '工作区', links: [
      { id: 'overview', label: '工作台', icon: 'grid' },
      { id: 'local-tasks', label: '本机任务', icon: 'list' },
    ] },
    { name: 'Hub', links: [
      { id: 'tasks', label: 'Agent 任务', icon: 'send' },
      { id: 'instances', label: '授权实例', icon: 'folder' },
      { id: 'sessions', label: '会话记录', icon: 'inbox' },
    ] },
  ] as const
</script>

<aside class="sidebar" aria-label="工作台侧栏">
  <a class="brand" href="/" aria-label="abr 工作台首页">
    <span class="brand-mark" aria-hidden="true">a<span>.</span></span>
    <span class="brand-word">abr<small>Agent Workbench</small></span>
  </a>
  <nav aria-label="工作台导航">
    {#each groups as group (group.name)}
      <div class="nav-group">
        <p class="nav-caption">{group.name}</p>
        {#each group.links as link (link.id)}
          <button type="button" class:active={view === link.id} aria-current={view === link.id ? 'page' : undefined}
            onclick={() => select(link.id)} title={link.label} aria-label={link.label}>
            <IrisIcon name={link.icon} size={18} />
            <span>{link.label}</span>
          </button>
        {/each}
      </div>
    {/each}
  </nav>
</aside>
