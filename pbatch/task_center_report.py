"""Responsive global task view. Data is fetched as JSON, never embedded as HTML."""
from __future__ import annotations

from . import pwa_shell
from .task_center_browse import BROWSE_MARKUP, BROWSE_SCRIPT, BROWSE_STYLE
from .task_center_control import CONTROL_MARKUP, CONTROL_SCRIPT, CONTROL_STYLE
from .task_center_intent_report import INTENT_SCRIPT
from .task_center_instances_view import INSTANCES_MARKUP, INSTANCES_SCRIPT, INSTANCES_STYLE
from .task_center_layout import LAYOUT_NAV, LAYOUT_RECORD, LAYOUT_SCRIPT, LAYOUT_STYLE
from .task_center_record_export import RECORD_EXPORT_SCRIPT
from .task_center_history_view import HISTORY_SCRIPT, HISTORY_STYLE
from .task_center_outputs_view import OUTPUTS_SCRIPT, OUTPUTS_STYLE
from .task_center_owned_tasks_view import OWNED_TASKS_MARKUP, OWNED_TASKS_SCRIPT, OWNED_TASKS_STYLE
from .task_center_task_history_view import TASK_HISTORY_MARKUP, TASK_HISTORY_SCRIPT, TASK_HISTORY_STYLE
from .task_center_sources_view import SOURCES_MARKUP, SOURCES_SCRIPT, SOURCES_STYLE
from .task_center_attention_report import ATTENTION_SCRIPT
from .task_center_mobile import MOBILE_MARKUP, MOBILE_NOTE, MOBILE_SCRIPT, MOBILE_STYLE


_PAGE = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>全局任务中心 · pi-batch</title>
<style>
body{font-family:system-ui,sans-serif;margin:1rem;color:#222;max-width:1400px}
h1{font-size:1.4rem} .note{color:#555} #error{color:#a21}
.table-wrap{overflow:auto} table{border-collapse:collapse;width:100%;font-size:.9rem}
td,th{padding:.6rem;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}
button,select{font:inherit;padding:.5rem;margin:.25rem} .bad{background:#fff3f3}
pre{background:#f5f5f5;padding:1rem;white-space:pre-wrap;overflow-wrap:anywhere}
#task-summary{border:1px solid #ccc;border-radius:.5rem;padding:1rem;overflow-wrap:anywhere;scroll-margin-top:.5rem}
#task-summary dl{display:grid;grid-template-columns:minmax(5rem,auto) 1fr;gap:.5rem 1rem}
#task-summary dd{margin:0;white-space:pre-wrap}
.intent-hint{border-bottom:1px solid #ddd;padding:.5rem} #intent-detail p{white-space:pre-wrap;overflow-wrap:anywhere}
summary{cursor:pointer;padding:.5rem} #intents td{overflow-wrap:anywhere}
@media(max-width:600px){body{margin:.5rem}td,th{min-width:6rem}}
__MOBILE_STYLE__
__CONTROL_STYLE__
__BROWSE_STYLE__
__LAYOUT_STYLE__
__HISTORY_STYLE__
__SOURCES_STYLE__
__INSTANCES_STYLE__
__OUTPUTS_STYLE__
__OWNED_TASKS_STYLE__
__TASK_HISTORY_STYLE__
</style></head><body>
<h1>全局任务中心</h1>
<p class="note">账本只读；当前项目执行需显式启用。</p>
<section id="connection-panel" class="connect">
<p id="connection" role="status" aria-live="polite">未连接：需要访问令牌。</p>
<form id="token-form" autocomplete="off">
<label>访问令牌 <input id="token-input" type="password" autocomplete="off" spellcheck="false"></label>
<button id="connect" type="submit">连接</button>
</form>
</section>
__LAYOUT_NAV__
<label>项目 <select id="source"><option value="">所有已接入项目</option></select></label>
<button id="refresh">刷新</button><span id="task-count">等待新的任务快照</span>
<details id="snapshot-metadata"><summary>项目来源与窗口统计</summary>
<p class="note">账本区只读取已接入记录。当前项目执行区需明确启用和提交；执行结果与目标验收分别核对。</p>
__MOBILE_NOTE__<span id="summary"></span>
__SOURCES_MARKUP__
</details>
__BROWSE_MARKUP__
<p id="error" role="status"></p>
__INSTANCES_MARKUP__
<section id="task-workspace" aria-label="任务列表">
__MOBILE_VIEW__
<div class="table-wrap desktop-tasks"><table><thead><tr><th>项目 / 类型</th><th>任务</th>
<th>最近状态 / 步骤</th><th>时长</th><th>模型配置</th><th>Token / 费用</th>
<th>产物 / 验收</th><th>详情</th></tr></thead><tbody id="tasks"></tbody></table></div>
<p id="attention-summary" role="status">等待新快照。</p>
</section>
__LAYOUT_RECORD__
__OWNED_TASKS_MARKUP__
__CONTROL_MARKUP__
<details id="more-observations"><summary>更多观测与记录（只读）</summary>
<h2>需关注事实（不是干预授权）</h2>
<p class="note">仅来自已接入的有界记录；不是实时预检、根因或必做操作。静默不算故障，未知不是零；未连接通知/执行器。</p>
<div class="table-wrap"><table><thead><tr><th>项目 / 来源</th><th>完整记录引用</th>
<th>观察事实</th><th>详情</th></tr></thead><tbody id="attention"></tbody></table></div>
<h2>明确登记的目标与验收记录</h2>
<p class="note">记录的操作人身份未认证；证据字节匹配不等于测试或语义独立验证。</p>
<div class="table-wrap"><table><thead><tr><th>项目 / 目标</th><th>标准 / 记录</th>
<th>最近步骤 / 声明下一步</th><th>关联消耗（窗口）</th><th>详情</th></tr></thead><tbody id="goals"></tbody></table></div>
<h2>授权历史的意图线索（候选推断，不是执行授权）</h2>
<p class="note">只展示显式授权的有界、脱敏线索；原生分支/用户范围不是全历史。角色与署名未认证，原始正文不回传。</p>
<div class="table-wrap"><table><thead><tr><th>目标 / 角色通道</th><th>授权 / 覆盖</th>
<th>当前线索</th><th>详情</th></tr></thead><tbody id="intents"></tbody></table></div>
<h2>恢复请求登记（不是执行授权）</h2>
<p class="note">限制由本地操作人声明，未核验原截止时间/预算，未连接执行器；署名未认证。</p>
<div class="table-wrap"><table><thead><tr><th>项目 / 请求</th><th>绑定阶段 / 状态</th>
<th>声明限制（不等于剩余预算）</th><th>只读检查 / 阻塞</th><th>详情</th></tr></thead><tbody id="repairs"></tbody></table></div>
<h2>显式登记的资源与保留计划</h2>
<p class="note">只统计登记资源，不是磁盘全量体检。72 小时到期只触发复核，所有计划仍为保留；无归档/删除按钮。</p>
<div class="table-wrap"><table><thead><tr><th>项目 / 登记路径</th><th>类型 / 当前元数据</th>
<th>保留策略 / 复核日期</th><th>计划 / 详情</th></tr></thead><tbody id="resources"></tbody></table></div>
<h2>本地最小反馈草案（未复现、未上传）</h2>
<p class="note">仅登记显式选择的合成案例；synthetic 是操作人声明，不是独立证明。正文不回传，无执行、上传或发布按钮。</p>
<div class="table-wrap"><table><thead><tr><th>项目 / 草案</th><th>状态 / 摘要</th>
<th>求证阶段</th><th>详情</th></tr></thead><tbody id="feedback"></tbody></table></div>
<h2>进程活动（不等于任务进展）</h2>
<p class="note">仅已知登记窗口；PID 探测包含权限/未知结果，不能核验原进程身份或活性。
心跳差值不是有效进展，未来时钟/缺失数据为未追踪；无控制或清场权。</p>
<div class="table-wrap"><table><thead><tr><th>项目目录</th><th>PID / 保守观察</th>
<th>登记状态 / 心跳</th></tr></thead><tbody id="activity"></tbody></table></div>
</details>
<p class="note">每 5 秒读取有界窗口，无模型调用；历史耗时先验不是实时 ETA。修复、清场与上传未启用。</p>
<script>
const $=(id)=>document.getElementById(id)||null;
let workspaceControl={host:()=>{},draft:()=>false,draftButton:()=>{}};
let taskBrowser={host:()=>{}};
let instanceBrowser={host:()=>{}};
let recordExport={clear:()=>{},select:()=>{},commit:()=>{},sync:()=>{}};
let taskHistory={show:()=>{},clear:()=>{}};
let taskOutputs={select:()=>{},host:()=>{},sync:()=>{}};
let ownedTasks={host:()=>{},sync:()=>{}};
let localTaskHistory={host:()=>{},sync:()=>{}};
let sourceCoverage={clear:()=>{},commit:()=>{},sync:()=>{}};
let token=(new URLSearchParams(location.search).get('token')||'').trim();
if(token&&typeof history!=='undefined'&&history&&history.replaceState){
  try{const cleaned=new URL(location.href);cleaned.searchParams.delete('token');
    history.replaceState(null,'',cleaned.pathname+cleaned.search+cleaned.hash);}catch(ignore){}
}
const source=document.getElementById('source');
const tbody=document.getElementById('tasks');
const detail=document.getElementById('detail');
let selected='',selectedGoal='',selectedIntent='',selectedRepair='',selectedResource='',selectedFeedback='',busy=false,requestVersion=0,pending=null;
let connected=!!token,probePending=!token,authBlocked=false,polling=false,pollTimer=null,lastSuccess='';
const shown=(v)=>v===null||v===undefined?'未追踪':String(v);
const recorded=(v)=>v===null||v===undefined||v===''?'未追踪':String(v);
const seconds=(v)=>v===null||v===undefined?'未追踪':String(v)+' 秒';
function modelConfiguration(task){
  const rows=Array.isArray(task.llm)?task.llm:[];
  if(!rows.length)return '模型配置 未追踪；thinking 未追踪（不推断请求配置）';
  return rows.map(item=>{
    const thinking=item&&item.thinking;
    const value=thinking===null||thinking===undefined||thinking===''?
      '未追踪（不推断请求配置）':
      thinking+'（记录的请求配置，非 provider 确认的强度或时长）';
    return (item&&item.provider||'?')+'/'+(item&&item.model||'?')+'；thinking '+value;
  }).join('；');
}
function viewHook(kind,payload){
  workspaceControl.host(kind,payload||{});taskBrowser.host(kind);instanceBrowser.host(kind);taskOutputs.host(kind,payload||{});ownedTasks.host(kind);localTaskHistory.host(kind);
  if(typeof window==='undefined'||!window||typeof window.pbatchMobileView!=='function')return;
  window.pbatchMobileView(kind,payload||{});
}
function setConnection(text){const node=$('connection');if(node)node.textContent=text;}
function showTokenForm(show){const form=$('token-form');if(form)form.hidden=!show;}
function noteSuccess(){lastSuccess=new Date().toISOString();
  setConnection('已连接；最近成功刷新 '+lastSuccess+'；每 5 秒自动刷新。');showTokenForm(false);}
function noteStale(reason){viewHook('unavailable',{});setConnection('连接中断：'+reason+'；最近成功刷新 '+(lastSuccess||'无')+
  '；当前数据不可用（不是零或空成功）。');}
function noteDenied(reason){viewHook('denied',{});setConnection('认证失败：'+reason+
  '；数据已清除，自动刷新已停止，请输入访问令牌重新连接。');showTokenForm(true);}
function stopPolling(){polling=false;if(pollTimer!==null&&typeof clearInterval==='function')clearInterval(pollTimer);pollTimer=null;}
function startPolling(){if(polling)return;polling=true;pollTimer=setInterval(refresh,5000);}
async function getJson(path,signal){
  const response=await fetch(path,{headers:token?{'Authorization':'Bearer '+token}:{},cache:'no-store',signal});
  if(response.status===401||response.status===403){const denied=new Error('HTTP '+response.status);denied.auth=true;throw denied;}
  let value;
  try{value=await (taskBrowser.enabled?taskBrowser.json(response):response.json());}catch(error){if(taskBrowser.enabled)throw error;throw new Error('响应不是有效 JSON');}
  if(!response.ok){const failure=new Error(value.error||('HTTP '+response.status));failure.code=value.code;failure.status=response.status;throw failure;}
  return value;
}
function cell(tr,text){const td=document.createElement('td');td.textContent=text;tr.appendChild(td);return td;}
function resources(item){
  const usage=item.usage,bill=item.billing;
  const amounts=bill.currency_totals.map(row=>shown(row.reported_amount)+' '+row.currency).join('；');
  return shown(usage.total_tokens)+' tokens ('+usage.token_coverage+')；费用 '+
    (amounts||'币种/费用未追踪')+' ('+bill.financial_coverage+')；币种缺失 '+bill.unknown_currency_observations+
    ' 条 / 金额缺失 '+bill.missing_amount_observations+' 条；CLI 完成观测 '+shown(usage.calls)+
    '；provider 请求观测 '+shown(bill.provider_requests.observed_total)+
    '；usage 响应记录 '+shown(bill.assistant_usage_messages.observed_total)+'（非请求数，非全程账单）';
}
function renderTask(task){
  const tr=document.createElement('tr');
  if(task.analysis.flags.length||task.status.toLowerCase().includes('fail'))tr.className='bad';
  cell(tr,task.project+' / '+task.kind);
  cell(tr,task.title||task.local_task_id);
  const execution=(task.scheduling||{}).execution_status;
  cell(tr,task.status+' / '+(task.flow.last_observed_stage||task.phase)+
    '; 声明下一步 '+shown(task.flow.next_stage)+' ('+task.flow.next_status+')'+
    (typeof execution==='string'?'；执行结果 '+execution+'（非合并/验收）':'')+
    '；合并记录 '+recorded(task.delivery.merge_status));
  const priorInterval=(task.forecast||{}).prior_remaining_interval_seconds;
  cell(tr,shown(task.time.elapsed_wall_seconds)+' 秒；剩余 '+shown(task.time.remaining_seconds)+
    '; 历史耗时先验 '+shown(task.forecast.duration_range_seconds)+' (非实时 ETA)'+
    '；'+(Array.isArray(priorInterval)?'先验剩余区间 '+priorInterval.join('–')+
      ' 秒（非实时 ETA；remaining/eta 为 null）':
      '先验剩余区间 未追踪（'+shown((task.forecast||{}).prior_remaining_basis)+'）')+
    '；调度排队 '+seconds((task.scheduling||{}).queue_wait_seconds)+
    '；调度执行 '+seconds((task.scheduling||{}).execution_wall_seconds));
  cell(tr,modelConfiguration(task));
  cell(tr,resources(task.consumption||task));
  cell(tr,shown(task.delivery.present_files)+'/'+shown(task.delivery.declared_files)+
    ' 文件存在；目标记录 '+(task.goal_links.map(g=>g.acceptance).join(', ')||'未追踪'));
  const button=document.createElement('button');
  button.textContent=task.repair_preview&&task.repair_preview.applicability==='failure_observation'?
    '失败 / 恢复预览（只读）':'详情';
  button.addEventListener('click',()=>showTaskDetail(task.task_id,task));
  cell(tr,'').appendChild(button);tbody.appendChild(tr);
}
function renderGoal(goal){
  const tr=document.createElement('tr');
  cell(tr,goal.project+' / '+goal.statement);
  cell(tr,goal.progress.matching_attestations+'/'+goal.progress.criteria+' 个证据匹配的记录；'+goal.acceptance);
  cell(tr,goal.flow?(shown(goal.flow.last_observed_stage)+' → '+shown(goal.flow.next_stage)+
    ' ('+goal.flow.next_status+'；非执行授权)'):'执行计划未追踪');
  cell(tr,resources(goal.consumption)+(goal.consumption.shared_execution_observations?
    '；存在共享调用，不可跨目标相加':'')+'；独立验收未验证');
  const button=document.createElement('button');button.textContent='详情';
  button.addEventListener('click',()=>{selected='';selectedIntent='';selectedRepair='';selectedResource='';selectedFeedback='';selectedAttention='';selectedGoal=goal.goal_id;
    clearIntentPanel();detail.textContent=JSON.stringify(goal,null,2);revealRecordDetails('record');});
  cell(tr,'').appendChild(button);document.getElementById('goals').appendChild(tr);
}
function renderRepair(item){
  const tr=document.createElement('tr');
  cell(tr,item.project+' / '+item.repair_id);
  cell(tr,item.receipt.stage_label+' / '+item.status+'；非执行授权');
  const limits=item.limits;
  cell(tr,'声明截止 '+limits.requested_deadline_at+'；尝试上限 '+limits.max_attempts+
    '；耗时上限 '+limits.max_elapsed_seconds+' 秒；Token 上限 '+limits.max_total_tokens+
    '；费用上限 '+limits.max_cost.amount+' '+limits.max_cost.currency+'（未核验原限制）');
  const assessment=item.assessment;
  cell(tr,assessment?('不可执行 / '+assessment.decision+'；阻塞 '+assessment.blockers.join('；')):
    '检查不可用；不可执行');
  const button=document.createElement('button');button.textContent='请求详情（只读）';
  button.addEventListener('click',()=>{selected='';selectedGoal='';selectedIntent='';selectedResource='';selectedFeedback='';selectedAttention='';selectedRepair=item.repair_id;
    clearIntentPanel();detail.textContent=JSON.stringify(item,null,2);revealRecordDetails('record');});
  cell(tr,'').appendChild(button);document.getElementById('repairs').appendChild(tr);
}
function renderResource(item){
  const tr=document.createElement('tr');
  cell(tr,item.project+' / '+item.relative_path_display);
  cell(tr,item.declared_kind+' / '+item.availability.state+'；文件字节 '+shown(item.availability.observed_file_bytes)+
    '（目录总量/内容未复验）');
  cell(tr,item.policy+'；复核日期 '+item.review_at+'；过期不是删除批准');
  const button=document.createElement('button');button.textContent='保留计划（只读）';
  button.addEventListener('click',()=>{selected='';selectedGoal='';selectedIntent='';selectedRepair='';
    selectedFeedback='';selectedAttention='';selectedResource=item.resource_id;clearIntentPanel();detail.textContent=JSON.stringify(item,null,2);revealRecordDetails('record');});
  cell(tr,'保留；未授清场权 ').appendChild(button);document.getElementById('resources').appendChild(tr);
}
function safeFeedback(item){return item.status==='local_draft_only'&&item.state==='draft'?item:
  {...item,summary:null,duplicate_inspection:null};}
function feedbackMatches(item){
  const matches=item.duplicate_inspection;
  return matches?'内容元数据匹配候选 '+shown(matches.observed_matches)+'；'+matches.selection+
    '（非同根因、非完整去重；副本未复核）':'内容匹配不可用；不复用旧关联';
}
function renderFeedback(item){
  item=safeFeedback(item);
  const tr=document.createElement('tr');cell(tr,item.project+' / '+item.feedback_id);
  cell(tr,item.status+' / '+(item.summary||'摘要已撤回或当前来源定义不匹配'));
  cell(tr,'独立复现未完成；根因仅未验证假设；修复/回归/发布/原任务验收未求证；'+feedbackMatches(item));
  const button=document.createElement('button');button.textContent='草案元数据（只读）';
  button.addEventListener('click',()=>{selected='';selectedGoal='';selectedIntent='';selectedRepair='';selectedResource='';
    selectedAttention='';selectedFeedback=item.feedback_id;clearIntentPanel();detail.textContent=JSON.stringify(item,null,2);revealRecordDetails('record');});
  cell(tr,'未授执行/上传权 ').appendChild(button);document.getElementById('feedback').appendChild(tr);
}
__LAYOUT_SCRIPT__
__INTENT_VIEW_SCRIPT__
__ATTENTION_VIEW_SCRIPT__
function clearIntentPanel(){
  clearTaskSummary();
  const pane=document.getElementById('intent-detail');pane.replaceChildren();pane.hidden=true;
}
function showTaskDetail(taskId,task){
  selectedGoal='';selectedIntent='';selectedRepair='';selectedResource='';selectedFeedback='';selectedAttention='';
  selected=taskId;clearIntentPanel();
  renderTaskSummary(task);
  detail.textContent=task?JSON.stringify(task,null,2):'该任务不在本次窗口中；不代表已完成或已删除。';
  if(task)revealRecordDetails('task');
}
function clearTaskSummary(){
  if(!selected)taskOutputs.select(null);
  recordExport.select(null);
  workspaceControl.draftButton(null,'');
  const node=$('task-summary');if(!node)return;
  node.replaceChildren();node.hidden=true;
}
function renderTaskSummary(task){
  clearTaskSummary();taskOutputs.select(task);const node=$('task-summary');if(!node||!task)return;
  const title=document.createElement('h3');title.textContent=task.title||task.local_task_id;
  const fields=[['项目',task.project],['记录状态',task.status],['最近记录原因',(task.analysis||{}).latest_reason||'未追踪'],
    ['最近步骤',task.flow.last_observed_stage||task.phase],
    ['累计耗时',seconds(task.time.elapsed_wall_seconds)],
    ['模型配置',modelConfiguration(task)],
    ['执行结果',(task.scheduling||{}).execution_status||'未追踪'],
    ['合并记录',recorded(task.delivery.merge_status)],
    ['目标验收',task.goal_links.map(item=>item.acceptance).join('；')||'未追踪'],
    ['来源 ID',task.source_id],['运行 ID',task.run_id],['任务 ID',task.task_id]];
  const list=document.createElement('dl');
  fields.forEach(([label,value])=>{const term=document.createElement('dt'),description=document.createElement('dd');
    term.textContent=label;description.textContent=recorded(value);list.appendChild(term);list.appendChild(description);});
  const note=document.createElement('p');note.className='note';
  note.textContent='这是已读取的任务记录；执行完成与目标验收分别核对。取消或继续执行须通过原执行者的授权入口。';
  const draft=document.createElement('button');draft.type='button';draft.disabled=true;draft.textContent='把已读摘要追加为新指令';
  workspaceControl.draftButton(draft,task.source_id);
  draft.addEventListener('click',()=>workspaceControl.draft(task));
  node.appendChild(title);node.appendChild(list);node.appendChild(note);node.appendChild(draft);node.hidden=false;
  recordExport.select(task);
}
if(typeof window!=='undefined'&&window){window.pbatchTaskCenter={showTaskDetail:showTaskDetail};}
function clearView(note){
  recordExport.clear();
  sourceCoverage.clear();
  ['tasks','goals','intents','repairs','resources','feedback','activity'].forEach(id=>document.getElementById(id).replaceChildren());
  clearIntentPanel();clearAttention();detail.textContent=note;
  viewHook('clear',{note:note});
}
async function refresh(force=false){
  if(authBlocked||(!connected&&!probePending))return;
  probePending=false;
  if(busy&&!force)return;
  const version=++requestVersion,chosen=source.value;let browseRequest=null;
  clearView('正在读取有界快照；不展示旧的缓存记录。');
  document.getElementById('summary').textContent='等待读取的新快照；旧统计不是当前事实。';
  document.getElementById('error').textContent='';
  if(selectedAttention)detail.textContent='正在核对关注事实；不展示旧引用。';
  if(pending)pending.abort();
  const controller=new AbortController();pending=controller;busy=true;
  let timedOut=false;
  const timer=typeof setTimeout==='function'?setTimeout(()=>{timedOut=true;controller.abort();},15000):null;
  if(selectedFeedback)detail.textContent='正在核对反馈草案；不展示旧的缓存记录。';
  if(selectedResource)detail.textContent='正在核对保留计划；不展示旧的缓存记录。';
  if(selectedIntent)detail.textContent='正在重新核对历史授权；不展示旧的缓存线索。';
  if(selectedRepair)detail.textContent='正在重新核对请求状态；不展示旧的缓存记录。';
  try{
    browseRequest=taskBrowser.capture(chosen);
    const view=await getJson(browseRequest.path,controller.signal);
    if(version!==requestVersion||chosen!==source.value||!taskBrowser.current(browseRequest))return;
    taskBrowser.admit(view,browseRequest);admitAttention(view,chosen);
    if(!chosen){
      const options=[new Option('所有已接入项目','')];
      view.sources.forEach(s=>options.push(new Option(s.name,s.source_id)));
      source.replaceChildren(...options);
    }
    tbody.replaceChildren();view.tasks.forEach(renderTask);
    document.getElementById('goals').replaceChildren();view.goals.forEach(renderGoal);
    document.getElementById('intents').replaceChildren();
    view.intents.forEach(item=>renderIntent(item,view.goals,view.sources));
    (view.repairs||[]).forEach(renderRepair);
    (view.resources||[]).forEach(renderResource);
    (view.feedback||[]).forEach(renderFeedback);
    renderAttention(view);
    const activity=document.getElementById('activity');activity.replaceChildren();
    view.activity.processes.forEach(p=>{const tr=document.createElement('tr');
      cell(tr,p.workspace);cell(tr,p.pid+' / '+p.presence);
      cell(tr,p.registered_status+' / 心跳距今 '+shown(p.heartbeat_age_seconds)+' 秒');
      activity.appendChild(tr);});
    viewHook('tasks',{tasks:view.tasks.map(item=>({task:item,
      resources:resources(item.consumption||item)})),sources:view.sources,generatedAt:view.generated_at});
    const task=view.tasks.find(t=>t.task_id===selected);
    if(selected){renderTaskSummary(task);detail.textContent=task?JSON.stringify(task,null,2):'该任务不在本次窗口中；不代表已完成或已删除。';}
    if(selectedGoal){const goal=view.goals.find(g=>g.goal_id===selectedGoal);
      detail.textContent=goal?JSON.stringify(goal,null,2):'目标不在当前已接入视图中；不代表已完成。';}
    if(selectedIntent){const item=view.intents.find(i=>i.intent_id===selectedIntent);
      if(item)showIntent(item,view.goals,view.sources);
      else{clearIntentPanel();detail.textContent='历史不在当前视图中；不代表已删除或仍有授权。';}}
    if(selectedRepair){const item=(view.repairs||[]).find(r=>r.repair_id===selectedRepair);
      detail.textContent=item?JSON.stringify(item,null,2):'请求不在当前视图中；不代表已执行、撤回或仍有效。';}
    if(selectedResource){const item=(view.resources||[]).find(r=>r.resource_id===selectedResource);
      detail.textContent=item?JSON.stringify(item,null,2):'资源登记不在当前视图中；不代表已删除或可清场。';}
    if(selectedFeedback){const item=(view.feedback||[]).find(r=>r.feedback_id===selectedFeedback);
      detail.textContent=item?JSON.stringify(safeFeedback(item),null,2):'草案不在当前视图中；不代表已上传、复现或仍有效。';}
    const mapping=view.execution_mapping||{};
    document.getElementById('summary').textContent='接入 '+view.sources.length+' 个来源；窗口观察到 '+
      view.observed_task_count+' 个任务；更新于 '+view.generated_at+
      '；执行映射：已验证 '+shown(mapping.verified_spawn_and_outcome)+'，缺 spawn 证据 '+
      shown(mapping.outcome_without_spawn_observation)+'（来源未验证，不是 0），spawn-only '+
      shown(mapping.spawn_only_active_observations)+'（不是存活），窗口 '+shown(mapping.coverage)+
      '，计数为下界 '+shown(mapping.unknown_not_zero)+'；不按标题/PID/时间戳推断，不代表验收或授权。';
    const problems=view.sources.flatMap(s=>s.coverage.filter(c=>c.error||c.malformed||c.truncated||c.incomplete)
      .map(c=>s.name+'/'+c.feed+': 数据不可读、损坏或窗口不完整'));
    document.getElementById('error').textContent=[...view.diagnostics,
      ...view.activity.diagnostics,...problems].join('；');
    taskBrowser.publish(view,browseRequest);connected=true;authBlocked=false;noteSuccess();
    recordExport.commit(view,browseRequest,version);
    sourceCoverage.commit(view,browseRequest,version);
  }catch(error){
    if(timer!==null&&typeof clearTimeout==='function')clearTimeout(timer);
    if(version!==requestVersion)return;
    if(error&&error.auth){
      authBlocked=true;connected=false;token='';stopPolling();requestVersion++;
      if(pending)pending.abort();pending=null;busy=false;
      clearView('认证失败，数据已清除；自动刷新已停止，请输入访问令牌重新连接。');
      document.getElementById('summary').textContent='未连接：需要访问令牌';
      document.getElementById('error').textContent='认证失败: '+(error.message||'unauthorized');
      noteDenied(error.message||'unauthorized');
      return;
    }
    if(taskBrowser.changed(error,browseRequest)){clearView('窗口变化，已清除旧页；正在重新读取首页。');return;}
    clearView('数据当前不可用，不能确认任务状态或历史授权。');
    document.getElementById('summary').textContent='数据不可用';
    document.getElementById('error').textContent='刷新失败: '+(timedOut?'请求超时（15 秒）':error.message);
    noteStale(timedOut?'请求超时':'网络、服务或视图错误');
  }finally{
    if(timer!==null&&typeof clearTimeout==='function')clearTimeout(timer);
    if(version===requestVersion){busy=false;pending=null;recordExport.sync();sourceCoverage.sync();taskOutputs.sync();ownedTasks.sync();localTaskHistory.sync();}
  }
}
const refreshButton=document.getElementById('refresh');
if(refreshButton)refreshButton.addEventListener('click',()=>{
  if(!connected||authBlocked){showTokenForm(true);setConnection('未连接：请先输入访问令牌。');return;}
  refresh(true);
});
source.addEventListener('change',()=>{
  if(!connected||authBlocked)return;
  viewHook('scope',{});
  selected='';selectedGoal='';selectedIntent='';selectedRepair='';selectedResource='';selectedFeedback='';selectedAttention='';
  clearView('正在读取所选来源，旧项目的记录和线索已移除。');
  document.getElementById('summary').textContent='等待所选来源的新快照';
  document.getElementById('error').textContent='';refresh(true);});
function connect(){
  const input=$('token-input');
  const value=input?String(input.value||'').trim():'';
  if(!value){setConnection('未连接：请输入访问令牌。');showTokenForm(true);return;}
  if(input)input.value='';
  token=value;connected=true;authBlocked=false;requestVersion++;viewHook('credential',{});
  if(pending)pending.abort();pending=null;busy=false;
  clearView('正在验证访问令牌；旧数据已移除。');
  document.getElementById('summary').textContent='等待连接后的新快照';
  document.getElementById('error').textContent='';
  setConnection('正在连接…');
  startPolling();refresh(true);
}
const tokenForm=$('token-form');
if(tokenForm)tokenForm.addEventListener('submit',(event)=>{
  if(event&&event.preventDefault)event.preventDefault();connect();});
if(document.addEventListener)document.addEventListener('visibilitychange',()=>{
  if(document.visibilityState==='visible'&&connected&&!authBlocked)refresh(true);});
if(token){showTokenForm(false);setConnection('已连接：使用内存中的访问令牌；每 5 秒自动刷新。');}
else{showTokenForm(true);setConnection('未连接：需要访问令牌；正在核对服务端认证要求。');}
__BROWSE_SCRIPT__
__CONTROL_SCRIPT__
__HISTORY_SCRIPT__
__RECORD_EXPORT_SCRIPT__
__SOURCES_SCRIPT__
__INSTANCES_SCRIPT__
__OUTPUTS_SCRIPT__
__OWNED_TASKS_SCRIPT__
__TASK_HISTORY_SCRIPT__
startPolling();refresh();
</script></body></html>"""


def page_html() -> str:
    owned_markup = OWNED_TASKS_MARKUP.replace('<h2>本服务任务</h2>',
        '<h2>本服务任务</h2>' + TASK_HISTORY_MARKUP + '<h3>当前服务内存任务</h3>', 1)
    html = _PAGE.replace("__BROWSE_STYLE__", BROWSE_STYLE).replace(
        "__BROWSE_MARKUP__", BROWSE_MARKUP).replace("__BROWSE_SCRIPT__", BROWSE_SCRIPT).replace(
        "__CONTROL_STYLE__", CONTROL_STYLE).replace(
        "__CONTROL_MARKUP__", CONTROL_MARKUP).replace("__CONTROL_SCRIPT__", CONTROL_SCRIPT).replace(
        "__MOBILE_STYLE__", MOBILE_STYLE).replace(
        "__MOBILE_VIEW__", MOBILE_MARKUP).replace("__MOBILE_NOTE__", MOBILE_NOTE).replace(
        "__INTENT_VIEW_SCRIPT__", INTENT_SCRIPT).replace(
        "__ATTENTION_VIEW_SCRIPT__", ATTENTION_SCRIPT).replace(
        "__LAYOUT_STYLE__", LAYOUT_STYLE).replace("__LAYOUT_NAV__", LAYOUT_NAV).replace(
        "__LAYOUT_RECORD__", LAYOUT_RECORD).replace("__LAYOUT_SCRIPT__", LAYOUT_SCRIPT).replace(
        "__HISTORY_STYLE__", HISTORY_STYLE).replace("__HISTORY_SCRIPT__", HISTORY_SCRIPT).replace(
        "__RECORD_EXPORT_SCRIPT__", RECORD_EXPORT_SCRIPT).replace(
        "__SOURCES_STYLE__", SOURCES_STYLE).replace("__SOURCES_MARKUP__", SOURCES_MARKUP).replace(
        "__SOURCES_SCRIPT__", SOURCES_SCRIPT).replace(
        "__INSTANCES_STYLE__", INSTANCES_STYLE).replace("__INSTANCES_MARKUP__", INSTANCES_MARKUP).replace(
        "__INSTANCES_SCRIPT__", INSTANCES_SCRIPT).replace(
        "__OUTPUTS_STYLE__", OUTPUTS_STYLE).replace("__OUTPUTS_SCRIPT__", OUTPUTS_SCRIPT).replace(
        "__OWNED_TASKS_STYLE__", OWNED_TASKS_STYLE).replace("__OWNED_TASKS_MARKUP__", owned_markup).replace(
        "__OWNED_TASKS_SCRIPT__", OWNED_TASKS_SCRIPT).replace("__TASK_HISTORY_STYLE__", TASK_HISTORY_STYLE).replace(
        "__TASK_HISTORY_SCRIPT__", TASK_HISTORY_SCRIPT)
    html = html.replace("</head>", pwa_shell.page_head() + "</head>", 1)
    return html.replace(
        "</body>",
        "<script>" + MOBILE_SCRIPT + "</script><script>" +
        pwa_shell.page_script() + "</script></body>", 1)
