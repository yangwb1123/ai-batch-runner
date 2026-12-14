"""Task-first native sections; navigation never changes execution or authorization."""

from .task_center_record_export import RECORD_EXPORT_MARKUP
from .task_center_history_view import HISTORY_MARKUP
from .task_center_outputs_view import OUTPUTS_MARKUP

LAYOUT_STYLE = """
#task-navigation{display:flex;flex-wrap:wrap;gap:.35rem 1rem;margin:.65rem 0}
#task-navigation a{padding:.2rem 0;overflow-wrap:anywhere}
#task-navigation .task-nav-short{display:none}
#task-workspace,#record-details-panel,#more-observations{scroll-margin-top:.5rem;min-width:0}
#record-details-panel{margin:1rem 0;overflow-wrap:anywhere}
#record-details-panel>h2{margin-bottom:.5rem}
#record-raw{margin:.75rem 0}#record-raw pre{max-height:32rem;overflow:auto}
#more-observations{border:1px solid #ddd;border-radius:.5rem;padding:.5rem;margin:1rem 0}
#more-observations>summary{font-weight:600}
#attention-summary{font-size:.9rem;overflow-wrap:anywhere}
@media(max-width:600px){
#task-navigation{gap:.1rem .4rem;margin:.3rem 0;font-size:.9rem}
#task-navigation a{display:inline-flex;align-items:center;box-sizing:border-box;min-height:24px;padding:.1rem .15rem}
#task-navigation .task-nav-full{display:none}#task-navigation .task-nav-short{display:inline}
body>h1{margin:.5rem 0}body>p.note{margin:.5rem 0}
#connection-panel p{font-size:.9rem;line-height:1.4;margin:.5rem 0}
}
"""

LAYOUT_NAV = """
<nav id="task-navigation" aria-label="工作台区域">
<a id="instances-open" href="#workspace-instances">实例</a><a href="#task-workspace">任务列表</a><a href="#record-details-panel">记录详情</a>
<a id="owned-tasks-open" href="#owned-tasks">本服务任务</a>
<a href="#workspace-control-box" aria-label="当前项目会话"><span class="task-nav-full" aria-hidden="true">当前项目会话</span><span class="task-nav-short" aria-hidden="true">会话</span></a>
<a href="#more-observations" aria-label="更多观测"><span class="task-nav-full" aria-hidden="true">更多观测</span><span class="task-nav-short" aria-hidden="true">观测</span></a>
</nav>
"""

LAYOUT_RECORD = """
<section id="record-details-panel" tabindex="-1" aria-label="记录详情">
<h2>记录详情</h2><section id="intent-detail" hidden aria-live="polite"></section>
<section id="task-summary" hidden tabindex="-1" aria-label="任务详情摘要" aria-live="polite"></section>
__RECORD_EXPORT_MARKUP__
__HISTORY_MARKUP__
__OUTPUTS_MARKUP__
<details id="record-raw"><summary>原始记录（只读 JSON）</summary>
<pre id="detail">选择任务、目标或历史查看公开的只读投影。</pre></details>
</section>
""".replace('__RECORD_EXPORT_MARKUP__', RECORD_EXPORT_MARKUP).replace('__HISTORY_MARKUP__', HISTORY_MARKUP).replace('__OUTPUTS_MARKUP__', OUTPUTS_MARKUP)

LAYOUT_SCRIPT = """
function revealRecordDetails(kind){
  const raw=$('record-raw');if(raw)raw.open=kind!=='task';
  const target=$(kind==='task'?'task-summary':'record-details-panel');
  if(!target)return;
  if(typeof target.focus==='function')target.focus({preventScroll:true});
  if(typeof target.scrollIntoView==='function')target.scrollIntoView({block:'start'});
}
"""
