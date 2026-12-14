"""Idle-session confirmation and separately observed active/retained capacity."""

LIFECYCLE_MARKUP = """
<fieldset><legend>关闭空闲会话</legend>
<p id="wc-close-target" class="note"></p>
<label><input id="wc-confirm-close" type="checkbox" disabled>确认关闭当前空闲会话；代码及外部写入不会回滚</label>
<label id="wc-discard-wrap" hidden><input id="wc-discard-draft" type="checkbox" disabled>同时丢弃当前未发送的指令草稿</label>
<p class="note">仅关闭当前服务明确允许关闭的空闲会话。已关闭记录留在最多 8 条的内存窗口，后续创建可能淘汰创建时间最早的已确认关闭记录；需要保留时请先导出。</p>
<button id="wc-close" type="button" disabled>关闭空闲会话</button>
</fieldset>
"""

LIFECYCLE_SCRIPT = r"""
let closeConsent='',closeSuppressed=null;
function capacity(value){
  if(value===undefined)return null;
  const row=object(value);integer(row.session_limit,1,8);integer(row.retained_limit,8,8);
  integer(row.active_sessions,0,row.session_limit);integer(row.retained_sessions,row.active_sessions,8);
  integer(row.retired_sessions,0,Number.MAX_SAFE_INTEGER);return row;
}
function capacityFull(){return !!cfg&&!!cfg.capacity&&cfg.capacity.active_sessions>=cfg.capacity.session_limit;}
function closeIdentity(){
  return detail&&cfg?JSON.stringify([cfg.context,detail.session_id,detail.last_job_id,detail.status,
    detail.active_job_id,detail.can_close,navigation,edits]):'';
}
function resetCloseConsent(){closeConsent='';ui.closeConfirm.checked=false;ui.discard.checked=false;}
function canClose(){
  return canOperate()&&detail&&detail.can_close===true&&detail.status==='idle'&&!detail.active_job_id&&
    typeof detail.last_job_id==='string'&&(detail.last_job_id===''||/^job-[a-f0-9]{32}$/.test(detail.last_job_id))&&
    detail.session_id===selected&&ui.session.value===selected&&
    !(closeSuppressed&&closeSuppressed.session===selected&&closeSuppressed.job===detail.last_job_id);
}
function closeBody(){
  if(!canClose()||!ui.closeConfirm.checked||closeConsent!==closeIdentity()||
    (ui.prompt.value&&!ui.discard.checked))throw Error('请核对当前空闲会话，并明确确认关闭及草稿处理。');
  return {expected_last_job_id:detail.last_job_id};
}
function observeClose(value){
  if(closeConsent&&closeConsent!==closeIdentity())resetCloseConsent();
  if(closeSuppressed&&value.session_id===closeSuppressed.session&&
    (value.last_job_id!==closeSuppressed.job||['closed','close_unknown'].includes(value.status)))closeSuppressed=null;
}
function acceptedClose(value,original){
  resetCloseConsent();closeSuppressed={session:original.target,job:JSON.parse(original.body).expected_last_job_id};
  if(cfg&&cfg.context===original.context&&selected===original.selection&&selected===original.target&&
    navigation===original.navigation&&edits===original.edits&&ui.prompt.value===original.draft)ui.prompt.value='';
  feedback='关闭请求已受理，等待确认关闭；名额尚未确认释放。';
}
function confirmedCloseFeedback(){
  if(writing||uncertain||cancelUncertain||problem||!detail||!sameSource()||!lastReceipt||lastReceipt.action!=='close'||
    lastReceipt.status!=='completed'||lastReceipt.target!==detail.session_id||
    feedback!=='关闭请求已受理，等待确认关闭；名额尚未确认释放。')return '';
  if(detail.status==='closed')return '已确认关闭，已释放活动名额；记录仅保留有界窗口，目标验收仍需单独核对。';
  if(detail.status==='close_unknown')return '关闭结果未知，仍占用活动名额；只核对原服务，不重复尝试清理。';
  return '';
}
function renderLifecycle(){
  if(closeConsent&&closeConsent!==closeIdentity())resetCloseConsent();
  const c=cfg&&cfg.capacity;
  ui.capacity.textContent=cfg&&cfg.enabled?(c?'活动名额 '+c.active_sessions+' / '+c.session_limit+
    '；保留记录 '+c.retained_sessions+' / '+c.retained_limit+'；已淘汰 '+c.retired_sessions+'。'+
    (capacityFull()?' 活动名额已满；可显式关闭符合条件的空闲会话。':''):'活动名额及保留数量未知（服务未提供容量观测）。'):'';
  const allowed=canClose();ui.closeConfirm.disabled=!allowed;ui.discardWrap.hidden=!ui.prompt.value;
  ui.discard.disabled=!allowed||!ui.closeConfirm.checked;
  ui.close.disabled=!allowed||!ui.closeConfirm.checked||closeConsent!==closeIdentity()||!!ui.prompt.value&&!ui.discard.checked;
  ui.closeTarget.textContent=!detail?'先选择并核对会话。':detail.status==='closed'?'已观察到关闭终态；该会话不再占活动名额。':
    detail.status==='close_unknown'?'关闭结果未知，仍保留活动名额；请核对原服务，不会再次调用关闭。':
    detail.status==='closing'||closeSuppressed&&closeSuppressed.session===selected?'关闭请求已受理，等待确认关闭；不能据此认定执行副作用已回滚。':
    '关闭目标：'+detail.session_id+'；最后任务：'+(detail.last_job_id===undefined?'未知':detail.last_job_id||'尚未执行')+
    (detail.can_close!==true?'。当前服务未允许关闭此会话。':'。请核对后明确确认。');
}
ui.closeConfirm.addEventListener('change',()=>{closeConsent=ui.closeConfirm.checked?closeIdentity():'';ui.discard.checked=false;render();});
ui.discard.addEventListener('change',render);ui.close.addEventListener('click',()=>act('close'));
"""
