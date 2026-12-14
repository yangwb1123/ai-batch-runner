<details class="sources" id="access">
  <summary>数据来源与权限</summary>
  <dl>
    <div><dt>本机任务</dt><dd>读取指定项目的账本。访问码只在当前页面内有效。</dd></div>
    <div><dt>Hub 记录</dt><dd>实例和会话列表均受当前账号授权限制。心跳是最近一次登记的状态。</dd></div>
    <div><dt>执行与结果</dt><dd>写入需要任务控制授权。执行完成后仍需核对项目的验收结果。</dd></div>
  </dl>
</details>

<style>
  .sources { color: var(--iris-muted); padding: 12px 16px; border-block-start: 1px solid var(--iris-border); }
  summary { cursor: pointer; font-weight: 550; }
  dl { display: grid; gap: 10px; margin-block: 14px 0; }
  dt { color: var(--iris-foreground); font-weight: 550; }
  dd { margin: 2px 0 0; }
</style>
