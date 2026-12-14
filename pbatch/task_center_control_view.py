"""Literal, bounded presentation for the fixed-workspace control panel."""

from .task_center_control_export import EXPORT_MARKUP
from .task_center_control_lifecycle import LIFECYCLE_MARKUP
from .task_center_control_draft import DRAFT_MARKUP

CONTROL_STYLE = """
#workspace-control{border:1px solid #bbb;border-radius:.6rem;padding:1rem;margin:1rem 0;overflow-wrap:anywhere}
#workspace-control input,#workspace-control textarea{box-sizing:border-box;max-width:100%;font:inherit;padding:.5rem}
#workspace-control textarea{display:block;width:100%;min-height:7rem}
#workspace-control pre{max-height:22rem;overflow:auto}
#workspace-control fieldset{margin:.75rem 0;border:1px solid #ddd}
#wc-configuration{white-space:pre-wrap}.wc-round{border-top:1px solid #ddd;padding:.7rem 0}
#wc-problem{color:#a21}#wc-session{width:100%}#wc-retained-body{white-space:pre-wrap}
#wc-sessions-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,20rem),1fr));gap:.6rem}
.wc-session-card{min-width:0;border:1px solid #ddd;border-radius:.4rem;padding:.7rem}
.wc-session-card p{white-space:pre-wrap;margin:.4rem 0}
"""

CONTROL_MARKUP = """
<details id="workspace-control-box"><summary id="wc-caption">当前项目会话与执行入口</summary>
<section id="workspace-control" aria-label="当前项目受管会话">
<h2>当前项目受管会话</h2>
<p id="wc-access" role="status">连接后核对当前服务的执行配置。</p>
<p id="wc-configuration" class="note"></p>
<p id="wc-capacity" class="note" role="status"></p>
<p id="wc-problem" role="alert"></p><p id="wc-feedback" role="status"></p>
<div id="wc-enabled" hidden>
<p class="note">以下会话由当前服务持有。账本记录和其它项目筛选不授予进程控制权；创建会话与发送指令分别确认。</p>
<form id="wc-create-form"><label>新会话名称 <input id="wc-name" maxlength="128" autocomplete="off" disabled></label>
<button id="wc-create" type="submit" disabled>创建当前项目会话</button></form>
<label>受管会话 <select id="wc-session" disabled><option value="">选择当前服务持有的会话</option></select></label>
<button id="wc-refresh" type="button" disabled>刷新受管会话</button>
<details id="wc-sessions-overview"><summary>当前服务会话总览</summary>
<p id="wc-sessions-note" class="note" role="status">连接后读取当前服务持有的会话；不是 provider 或所有实例的全量历史。</p>
<p class="note">查看另一会话会按原选择规则清除当前未发送草稿和预览。服务记录的能力仅供核对，实际发送、取消或关闭仍在所选详情中确认。</p>
<div id="wc-sessions-list"></div></details>
<section id="wc-current" aria-label="受管会话现场" aria-live="polite"></section>
__EXPORT_MARKUP__
<form id="wc-send-form"><label>发送给所选会话的指令<textarea id="wc-prompt" maxlength="16384" disabled></textarea></label>
<p id="wc-prompt-budget" class="note">最多 16384 UTF-8 字节。只发送到上方所选的当前项目会话。</p>
<button id="wc-send" type="submit" disabled>发送指令</button></form>
__DRAFT_MARKUP__
<label><input id="wc-confirm-cancel" type="checkbox" disabled>确认取消当前显示的活动轮次</label>
<button id="wc-cancel" type="button" disabled>请求取消当前轮次</button>
__LIFECYCLE_MARKUP__
<div id="wc-reconcile" hidden aria-label="未决操作核对">
<p id="wc-unknown" role="alert"></p>
<details><summary>保留的原请求（仅本页内存）</summary><pre id="wc-retained-body"></pre></details>
<button id="wc-lookup" type="button" disabled>读取原请求回执</button>
<button id="wc-retry" type="button" disabled>用原目标、正文和 key 核对重试</button>
</div>
<div id="wc-cancel-reconcile" hidden aria-label="取消操作核对">
<p id="wc-cancel-unknown" role="alert"></p>
<details><summary>保留的取消请求（仅本页内存）</summary><pre id="wc-cancel-retained-body"></pre></details>
<button id="wc-cancel-lookup" type="button" disabled>读取取消请求回执</button>
<button id="wc-cancel-retry" type="button" disabled>用原活动任务和 key 核对取消请求</button>
</div>
<section id="wc-receipt" aria-label="最近操作回执" aria-live="polite"></section>
<details><summary>最近轮次与事件（有界窗口）</summary><div id="wc-turns"></div><div id="wc-events"></div></details>
<details><summary>服务近期操作记录</summary><div id="wc-requests"></div></details>
</div></section></details>
""".replace('__EXPORT_MARKUP__', EXPORT_MARKUP).replace('__LIFECYCLE_MARKUP__', LIFECYCLE_MARKUP).replace('__DRAFT_MARKUP__', DRAFT_MARKUP)

CONTROL_VIEW = r"""
const sessionOptionElements=new Map(),sessionOverviewCards=new Map();let sessionOverviewScope=null;
function node(tag,text,kind){const item=document.createElement(tag);if(text!==undefined)item.textContent=text;if(kind)item.className=kind;return item;}
function line(parent,label,value){parent.appendChild(node('p',label+'：'+(value===null||value===undefined||value===''?'未追踪':String(value))));}
function stateLabel(value){return ({idle:'空闲',starting:'启动中',queued:'已排队',running:'运行中',interrupting:'取消请求处理中',
  completed:'已记录完成',cancelled:'已记录取消终态',failed:'已记录失败',closed:'已关闭',closing:'等待确认关闭',close_unknown:'关闭结果未知',error:'会话异常',unknown:'结果未知',pending:'请求处理中'})[value]||String(value||'未追踪');}
function sameSource(){return !!cfg&&(!source.value||source.value===cfg.source_id);}
function activeTurn(){return detail&&detail.active_job_id;}
function renderConfiguration(){
  ui.enabled.hidden=!(cfg&&cfg.enabled);
  ui.caption.textContent='当前项目会话与执行入口'+(lostRisk?' · 先前有未确认提交，需原服务核对':'');
  if(cfg&&cfg.enabled&&!opened){ui.box.open=true;opened=true;}
  ui.configuration.textContent=cfg&&cfg.enabled?'固定项目：'+cfg.workspace+'\n执行配置：'+
    [cfg.configuration.agent,cfg.configuration.provider,cfg.configuration.model,cfg.configuration.runtime].map(v=>v||'未声明').join(' / ')+
    '；单轮等待上限 '+cfg.configuration.timeout_seconds+' 秒':'';
  ui.access.textContent=!active?'页面已离开，请重新输入令牌连接。':!connected||authBlocked?'请先连接任务中心。':!cfg?
    '尚未核对执行配置，控制不可用。':!cfg.enabled?'当前服务仅查看已有任务。需要执行时，请在目标项目显式启动 abr web --control。':
    !cryptoReady()?'浏览器缺少安全摘要能力，控制未启用；请使用本机回环或HTTPS安全上下文。':
    !sameSource()?'当前筛选是其它项目，控制已禁用；切回固定项目或所有已接入项目后再核对。':
    reading?'正在重新核对当前项目的受管会话…':'执行范围固定在上方项目；不会接管历史进程。';
}
function renderOptions(){
  const stamp=JSON.stringify(sessions.map(item=>[item.session_id,item.name,item.status,item.active_job_id]));
  if(stamp===optionsStamp){ui.session.value=selected;return;}optionsStamp=stamp;
  const first=node('option','选择当前服务持有的会话');first.value='';
  sessionOptionElements.clear();
  const options=[first];sessions.forEach(item=>{const option=node('option',(item.name||item.session_id)+' · '+stateLabel(item.status));option.value=item.session_id;options.push(option);sessionOptionElements.set(item.session_id,option);});
  ui.session.replaceChildren(...options);ui.session.value=selected;
}
function sessionOverviewIdentity(){
  return cfg&&cfg.enabled?{credential,context:cfg.context,workspace:cfg.workspace,source:cfg.source_id,choice:source.value,navigation}:null;
}
function sessionOverviewMatches(target){
  const now=sessionOverviewIdentity();return !!target&&!!now&&Object.keys(now).every(name=>now[name]===target[name]);
}
function canViewSessionCard(card){
  if(!fresh()||writing||!sessionOverviewMatches(card.target)||ui.session.value!==selected||
    sessionOverviewCards.get(card.id)!==card||sessions.filter(row=>row.session_id===card.id).length!==1)return false;
  const options=Array.from(ui.session.options||ui.session.children),matching=options.filter(option=>option.value===card.id);
  return matching.length===1&&matching[0]===sessionOptionElements.get(card.id)&&
    Array.from(ui.sessionsList.children).includes(card.element)&&Array.from(card.element.children).includes(card.button);
}
function viewSessionCard(card){
  if(card.id===selected||!canViewSessionCard(card))return;
  ui.session.value=card.id;changeSelectedSession();
}
function clearSessionOverview(){
  sessionOverviewCards.clear();sessionOverviewScope=null;ui.sessionsList.replaceChildren();
}
function sessionOverviewUnavailable(){
  if(!active||!connected||authBlocked||!token||credential!==token)return '尚未连接或认证已失效；没有可用的当前服务会话列表。';
  if(!cfg)return '尚未核对执行配置；没有可用的当前服务会话列表。';
  if(!cfg.enabled)return '当前服务仅查看已有任务，未启用受管会话列表。';
  if(!sameSource())return '当前筛选是其它项目；本服务会话总览已清除，请切回固定项目后核对。';
  return !fresh()?'会话读取尚未成功或已过期；请刷新后核对，不能使用旧列表。':'';
}
function createSessionCard(row,target){
  const element=node('article',undefined,'wc-session-card'),heading=node('h4'),fields={};element.appendChild(heading);
  ['identity','state','jobState','job','turn','error','capabilities'].forEach(name=>{fields[name]=node('p');element.appendChild(fields[name]);});
  const button=node('button','查看此会话','wc-session-view');button.type='button';element.appendChild(button);
  const card={id:row.session_id,target,element,heading,fields,button};button.addEventListener('click',()=>viewSessionCard(card));return card;
}
function overviewCapability(value){return value===true?'是':value===false?'否':'未追踪';}
function updateSessionCard(card,row){
  card.heading.textContent=row.name||row.session_id;
  card.fields.identity.textContent='会话 ID：'+row.session_id;
  card.fields.state.textContent='记录状态：'+stateLabel(row.status);
  card.fields.jobState.textContent='活动任务状态：'+(row.active_job_state?stateLabel(row.active_job_state):'未追踪');
  card.fields.job.textContent='活动任务 ID：'+(row.active_job_id||'当前无活动任务');
  card.fields.turn.textContent='活动轮次 ID：'+(row.active_turn_id||'未提供');
  card.fields.error.textContent=row.error?'已记录异常：'+row.error:'当前列表未记录异常；不是目标验收结论。';
  card.fields.capabilities.textContent='服务记录的能力：发送新指令 '+overviewCapability(row.can_send)+
    '；请求取消 '+overviewCapability(row.can_cancel)+'；关闭空闲会话 '+overviewCapability(row.can_close)+'。';
  card.button.textContent=card.id===selected?'正在查看':'查看此会话';card.button.disabled=card.id===selected||!canViewSessionCard(card);
}
function renderSessionOverview(){
  if(!ui.sessionsList||!ui.sessionsNote)return;
  const unavailable=sessionOverviewUnavailable();
  if(unavailable){clearSessionOverview();ui.sessionsNote.textContent=unavailable;return;}
  if(!sessionOverviewMatches(sessionOverviewScope)){clearSessionOverview();sessionOverviewScope=sessionOverviewIdentity();}
  const retained=new Set(sessions.map(row=>row.session_id));
  for(const [id,card] of sessionOverviewCards){if(!retained.has(id)){card.element.remove();sessionOverviewCards.delete(id);}}
  sessions.forEach(row=>{
    let card=sessionOverviewCards.get(row.session_id);
    if(!card){card=createSessionCard(row,sessionOverviewScope);sessionOverviewCards.set(row.session_id,card);ui.sessionsList.appendChild(card.element);}
    updateSessionCard(card,row);
  });
  ui.sessionsNote.textContent=(reading?'正在重新核对；以下仍是先前接纳的有界列表。':'')+
    (sessions.length?'已读取 '+sessions.length+' 个当前服务持有的会话。':'当前成功读取的服务内存窗口中没有保留会话。')+
    ' 最多保留 8 个；不是 provider 或所有实例的全量历史。'+
    (uncertain||cancelUncertain?'未决请求仍保留原目标、正文和 key；可查看其它会话，新执行仍锁定。':'');
}
function receiptTurn(){
  if(!detail||!sameSource()||!lastReceipt||lastReceipt.status!=='completed'||
    lastReceipt.target!==detail.session_id||!lastReceipt.result||!lastReceipt.result.job_id)return null;
  return detail.turns.slice().reverse().find(turn=>turn.job_id===lastReceipt.result.job_id&&
    ['completed','cancelled','failed','unknown'].includes(turn.status))||null;
}
function confirmedFeedbackTurn(){
  if(writing||uncertain||cancelUncertain||problem||
    !['指令请求已受理，等待执行结果。','取消请求已受理，等待执行者终态。'].includes(feedback))return null;
  return receiptTurn();
}
function renderLatestTurn(){
  if(detail.active_job_id||!detail.turns.length)return;
  const turn=detail.turns[detail.turns.length-1],section=node('section',undefined,'wc-round');
  section.id='wc-latest-turn';section.appendChild(node('h4','最近已记录轮次 · '+stateLabel(turn.status)));
  line(section,'任务 ID',turn.job_id);line(section,'轮次 ID',turn.turn_id);
  section.appendChild(node('p',turn.text_truncated?'回复片段已截断；完整性未确认。':'已记录回复片段（有界窗口）','note'));
  section.appendChild(node('pre',turn.text||'本轮未记录回复正文。'));replyDraftButton(section,turn);
  if(turn.reason)line(section,'已记录原因',turn.reason);
  section.appendChild(node('p','会话空闲不代表执行成功；已记录执行状态与目标验收分别核对。','note'));
  ui.current.appendChild(section);
}
function renderCurrent(){
  replyDraftButtons=[];ui.current.replaceChildren();ui.turns.replaceChildren();ui.events.replaceChildren();
  if(!detail||!sameSource())return;
  ui.current.appendChild(node('h3',detail.name||detail.session_id));
  line(ui.current,'会话 ID',detail.session_id);line(ui.current,'会话状态',stateLabel(detail.status));
  line(ui.current,'活动任务',detail.active_job_id);line(ui.current,'活动轮次',detail.active_turn_id);
  if(detail.error)line(ui.current,'已记录异常',detail.error);
  if(detail.active_job_id&&!detail.active_turn_id)line(ui.current,'轮次绑定','轮次标识待同步；取消请求将按当前活动任务 ID 重新核对。');
  if(detail.active_text){ui.current.appendChild(node('p','当前输出片段（不是完整回复）','note'));ui.current.appendChild(node('pre',detail.active_text));}
  renderLatestTurn();
  const coverage=detail.coverage;
  ui.turns.appendChild(node('p','最近轮次：返回 '+coverage.turns_returned+' / 服务内存窗口 '+coverage.turns_available_in_manager_window+
    '；不是全量历史。每条回复最多 '+coverage.reply_byte_limit+' 字节。','note'));
  detail.turns.slice(-10).reverse().forEach(turn=>{
    const article=node('article',undefined,'wc-round');article.appendChild(node('h4',stateLabel(turn.status)+' · '+(turn.turn_id||'轮次待同步')));
    line(article,'任务 ID',turn.job_id);article.appendChild(node('p','已记录指令摘录','note'));article.appendChild(node('pre',turn.prompt||''));
    article.appendChild(node('p',turn.text_truncated?'回复片段已截断':'已记录回复','note'));article.appendChild(node('pre',turn.text||''));
    if(turn.reason)line(article,'已记录原因',turn.reason);replyDraftButton(article,turn);ui.turns.appendChild(article);
  });
  ui.events.appendChild(node('p','已读取事件 '+coverage.events_returned+' / 服务内存窗口 '+coverage.events_available_in_manager_window+'。','note'));
  if(detail.active_job_state==='interrupting'||(cancelSuppressed&&detail.active_job_id===cancelSuppressed))line(ui.current,'取消观察','取消请求已提交，等待执行者终态。');
  const list=node('ul');detail.events.slice(-20).forEach(event=>{
    const payload=event.payload||{};const values=['state','status','reason','exit_code','success'].filter(key=>payload[key]!==undefined).map(key=>key+'='+String(payload[key]).slice(0,512));
    list.appendChild(node('li',event.kind+(values.length?' · '+values.join('；'):'')));
  });ui.events.appendChild(list);
}
function renderReceipt(){
  ui.receipt.replaceChildren();if(lastReceipt&&sameSource()){
    ui.receipt.appendChild(node('h3','最近操作回执'));line(ui.receipt,'操作',lastReceipt.action);line(ui.receipt,'原目标',lastReceipt.target||'创建新会话');
    line(ui.receipt,'请求状态',stateLabel(lastReceipt.status));line(ui.receipt,'请求 ID',lastReceipt.request_id);
    if(lastReceipt.error)line(ui.receipt,'已记录错误',typeof lastReceipt.error==='string'?lastReceipt.error:'服务未提供可读原因');
    const recorded=receiptTurn();
    if(recorded)ui.receipt.appendChild(node('p','该请求对应轮次：'+stateLabel(recorded.status)+'；不表示代码或外部写入已回滚，也不代表目标验收通过。','note'));
    else if(lastReceipt.action==='cancel'&&lastReceipt.status==='completed')ui.receipt.appendChild(node('p','取消请求已受理，仍须等待执行者终态；不表示代码或外部写入已回滚。','note'));
    else if(lastReceipt.action==='send'&&lastReceipt.status==='completed')ui.receipt.appendChild(node('p','指令请求已受理。执行结果和目标验收仍需分别核对。','note'));
    else if(lastReceipt.action==='close'&&lastReceipt.status==='completed')ui.receipt.appendChild(node('p',
      detail&&detail.session_id===lastReceipt.target&&detail.status==='closed'?'已观察到会话关闭终态；不表示任何写入已回滚或目标验收通过。':
      '关闭请求已受理，仍须观察会话已关闭才确认名额释放；不表示任何写入已回滚。','note'));
  }
  retainedView(uncertain,ui.reconcile,ui.unknown,ui.retained,'原提交');
  retainedView(cancelUncertain,ui.cancelReconcile,ui.cancelUnknown,ui.cancelRetained,'取消提交');
  ui.requests.replaceChildren();ui.requests.appendChild(node('p','近期最多 20 条；不是全服务没有未知请求的证明。其它页面的原请求须由原提交页核对。','note'));
  (sameSource()?recentReceipts:[]).slice(0,20).forEach(receipt=>{
    ui.requests.appendChild(node('p',receipt.request_id+' · '+receipt.action+' · '+stateLabel(receipt.status)));
  });
}
function retainedView(value,container,notice,body,label){
  container.hidden=!value;
  notice.textContent=value?(conflicts.has(value.key)?'原 key 与另一正文冲突，无法用该旧回执确认本页提交。原资料已保留，新指令仍锁定；请核对原提交页和服务记录。':
    value.action==='close'?'关闭提交结果尚未确认，新指令已锁定。关闭只核对原回执，不重复尝试清理；不能推断名额已释放或副作用已回滚。':
    label+'结果尚未确认。新指令已锁定；先读原回执，必要时显式用相同目标、正文和 key 核对。'):'';
  body.textContent=value&&sameSource()?JSON.stringify({action:value.action,target:value.target,request_id:value.key,body:JSON.parse(value.body)},null,2):'';
}
function render(){
  renderConfiguration();renderOptions();
  if(draftControl)draftControl.button.disabled=!canOperate()||!cfg||draftControl.sourceId!==cfg.source_id;
  const recorded=confirmedFeedbackTurn(),closed=confirmedCloseFeedback();
  ui.problem.textContent=problem;ui.feedback.textContent=closed||(recorded?
    '最近操作对应轮次：'+stateLabel(recorded.status)+'；目标验收仍需单独核对。':feedback);
  ui.budget.textContent=encoder.encode(ui.prompt.value).length+' / 16384 UTF-8 字节。只发送到上方所选的当前项目会话。';
  const usable=canOperate(), editable=!!cfg&&cfg.enabled&&sameSource()&&active&&connected&&!authBlocked;
  ui.name.disabled=!editable||writing;ui.create.disabled=!usable||capacityFull();ui.refresh.disabled=!editable||writing;
  ui.session.disabled=!editable||writing;ui.prompt.disabled=!editable||writing;
  ui.send.disabled=!usable||!detail||detail.can_send!==true||ui.session.value!==selected;
  ui.confirm.disabled=!canCancel();ui.cancel.disabled=ui.confirm.disabled||!ui.confirm.checked;
  ui.lookup.disabled=!canReconcile(uncertain);ui.retry.disabled=!canReconcile(uncertain)||uncertain&&uncertain.action==='close';
  ui.cancelLookup.disabled=!canReconcile(cancelUncertain);ui.cancelRetry.disabled=!canReconcile(cancelUncertain);
  renderReceipt();renderLifecycle();renderExport();renderDraftFiles();renderSessionOverview();
}
"""
