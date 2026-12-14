"""Workspace-bound browser controls; reuse the task page's private memory credential."""
from __future__ import annotations

from .task_center_control_view import CONTROL_MARKUP, CONTROL_STYLE, CONTROL_VIEW
from .task_center_control_export import EXPORT_SCRIPT
from .task_center_control_lifecycle import LIFECYCLE_SCRIPT
from .task_center_control_draft import DRAFT_SCRIPT

CONTROL_SCRIPT = r"""
workspaceControl=(()=>{
'use strict';
const panel=$('workspace-control');
if(!panel)return {host:()=>{},draft:()=>false,draftButton:()=>{}};
if(typeof TextEncoder==='undefined'||typeof TextDecoder==='undefined'||typeof AbortController==='undefined'||
  typeof crypto==='undefined'||!crypto.subtle||typeof crypto.subtle.digest!=='function'||typeof crypto.getRandomValues!=='function'){
  $('wc-access').textContent='浏览器缺少安全管理能力。已有任务仍可只读查看；执行请使用本机回环或HTTPS安全上下文及支持安全摘要的浏览器。';
  return {host:()=>{},draft:()=>false,draftButton:()=>{}};
}
const ui={box:$('workspace-control-box'),caption:$('wc-caption'),enabled:$('wc-enabled'),configuration:$('wc-configuration'),access:$('wc-access'),name:$('wc-name'),create:$('wc-create'),
  session:$('wc-session'),refresh:$('wc-refresh'),prompt:$('wc-prompt'),send:$('wc-send'),confirm:$('wc-confirm-cancel'),cancel:$('wc-cancel'),
  problem:$('wc-problem'),feedback:$('wc-feedback'),current:$('wc-current'),turns:$('wc-turns'),events:$('wc-events'),
  receipt:$('wc-receipt'),requests:$('wc-requests'),reconcile:$('wc-reconcile'),unknown:$('wc-unknown'),retained:$('wc-retained-body'),
  lookup:$('wc-lookup'),retry:$('wc-retry'),cancelReconcile:$('wc-cancel-reconcile'),cancelUnknown:$('wc-cancel-unknown'),
  cancelRetained:$('wc-cancel-retained-body'),cancelLookup:$('wc-cancel-lookup'),cancelRetry:$('wc-cancel-retry'),budget:$('wc-prompt-budget'),
  capacity:$('wc-capacity'),closeConfirm:$('wc-confirm-close'),discard:$('wc-discard-draft'),discardWrap:$('wc-discard-wrap'),
  close:$('wc-close'),closeTarget:$('wc-close-target'),download:$('wc-download'),exportNote:$('wc-export-note'),
  sessionsNote:$('wc-sessions-note'),sessionsList:$('wc-sessions-list')};
const prefix='/api/workspace-control',encoder=new TextEncoder(),decoder=new TextDecoder('utf-8',{fatal:true});
const mb=/^mb-[A-Za-z0-9_-]{8,80}$/,job=/^job-[A-Za-z0-9_-]{8,80}$/,keyPattern=/^wc-[a-f0-9]{32}$/;
const conflicts=new Set();
const sessionStates=['starting','idle','running','error','closed','closing','close_unknown'];
const operationStates=['pending','completed','failed','unknown'];
const executionStates=['queued','running','interrupting','completed','failed','cancelled','unknown'];
let cfg=null,sessions=[],selected='',detail=null,recentReceipts=[],lastReceipt=null,uncertain=null,cancelUncertain=null;
let reading=false,writing=false,active=true,credential='',acceptedAt=0,sequence=0,reader=null,writer=null,navigation=0,edits=0;
let problem='',feedback='',optionsStamp='',lostRisk=false,opened=false,draftControl=null,cancelSuppressed='';
const clock=()=>typeof performance!=='undefined'&&performance.now?performance.now():Date.now();
function object(value){if(!value||typeof value!=='object'||Array.isArray(value))throw Error('服务返回了无效对象');return value;}
function text(value,maximum,empty=true){
  if(typeof value!=='string'||value.length>maximum||(!empty&&!value))throw Error('服务返回了无效文本');
  const bytes=encoder.encode(value);if(bytes.length>maximum||decoder.decode(bytes)!==value)throw Error('服务文本编码或字节上限无效');return value;
}
function inputText(value,maximum,label,empty=true){try{return text(value,maximum,empty);}catch(error){throw Error(label+'需为有效文本，最多 '+maximum+' UTF-8 字节；原稿已保留。');}}
function integer(value,minimum,maximum){if(!Number.isSafeInteger(value)||value<minimum||value>maximum)throw Error('服务计数无效');return value;}
function identity(value,pattern){text(value,128,false);if(!pattern.test(value))throw Error('服务标识无效');return value;}
function configuration(value){
  const result=object(value);if(result.enabled===false)return {enabled:false};
  if(result.enabled!==true)throw Error('执行开关无效');text(result.context,256,false);text(result.workspace,4096,false);
  identity(result.source_id,/^src-[a-f0-9]{24}$/);const conf=object(result.configuration),limits=object(result.limits);
  ['agent','model','provider','runtime'].forEach(name=>text(conf[name],1024));
  integer(conf.timeout_seconds,1,Number.MAX_SAFE_INTEGER);integer(limits.sessions,1,8);
  if(limits.prompt_bytes!==16384||limits.requests!==128)throw Error('执行预算契约无效');const c=capacity(result.capacity);
  if(c&&c.session_limit!==limits.sessions)throw Error('容量上限与固定配置不一致');return result;
}
function configStamp(value){return value.enabled?JSON.stringify([value.context,value.workspace,value.source_id,value.configuration,value.limits]):'disabled';}
function summary(value){
  const row=object(value);identity(row.session_id,mb);text(row.name,512);text(row.created_at,128);
  if(row.managed!==true||!sessionStates.includes(row.status)||typeof row.controllable!=='boolean')throw Error('会话所有权或状态无效');
  text(row.active_job_id,128);text(row.active_turn_id,128);text(row.error,4096);
  if(row.active_job_id)identity(row.active_job_id,job);
  if(row.can_close!==undefined&&typeof row.can_close!=='boolean')throw Error('会话关闭能力无效');
  if(row.last_job_id!==undefined){text(row.last_job_id,36);if(row.last_job_id)identity(row.last_job_id,/^job-[a-f0-9]{32}$/);}
  if(typeof row.can_send!=='boolean'||typeof row.can_cancel!=='boolean'||typeof row.active_job_state!=='string'||
    (row.active_job_state&&!executionStates.includes(row.active_job_state)))throw Error('会话操作能力无效');return row;
}
function sessionDetail(value,id){
  const row=summary(value);if(row.session_id!==id)throw Error('会话详情目标不匹配');
  text(row.active_text,65536);if(row.active_text_is_excerpt!==true)throw Error('当前输出覆盖标记缺失');
  if(!Array.isArray(row.turns)||row.turns.length>10||!Array.isArray(row.events)||row.events.length>20)throw Error('会话窗口超限');
  const c=object(row.coverage);integer(c.turns_available_in_manager_window,row.turns.length,64);integer(c.events_available_in_manager_window,row.events.length,256);
  if(c.turns_returned!==row.turns.length||c.events_returned!==row.events.length||c.history_is_bounded!==true||c.reply_byte_limit!==16384)throw Error('会话覆盖声明无效');
  row.turns.forEach(turn=>{object(turn);identity(turn.job_id,job);text(turn.turn_id,128);text(turn.prompt,2048);text(turn.text,16384);text(turn.reason,4096);
    if(turn.prompt_is_excerpt!==true||typeof turn.text_truncated!=='boolean'||!executionStates.includes(turn.status))throw Error('轮次记录无效');});
  row.events.forEach(event=>{object(event);text(event.kind,256,false);object(event.payload);});return row;
}
function receipt(value,original=null){
  const row=object(value);identity(row.request_id,keyPattern);text(row.target,128);
  if(!['create','send','cancel','close'].includes(row.action)||!operationStates.includes(row.status))throw Error('操作回执无效');
  identity(row.body_sha256,/^[a-f0-9]{64}$/);
  if(original&&row.body_sha256!==original.body_sha256)throw Error('回执正文摘要与原请求不匹配');
  if(row.action==='create'&&row.target!==''||row.action!=='create'&&!mb.test(row.target))throw Error('操作目标无效');
  const expected={pending:202,completed:row.action==='create'?201:202,failed:409,unknown:500}[row.status];
  if(row.http_status!==expected)throw Error('操作状态与HTTP结果不一致');
  if(original&&(row.request_id!==original.key||row.action!==original.action||row.target!==original.target))throw Error('回执与原操作不匹配');
  if(row.status==='completed'){
    const result=object(row.result);identity(result.session_id,mb);
    if(row.action==='create'){if(result.managed!==true||!sessionStates.includes(result.status))throw Error('创建结果无效');}
    else if(row.action==='close'){if(result.session_id!==row.target||result.status!=='closing')throw Error('关闭受理结果无效');}
    else{if(result.session_id!==row.target)throw Error('执行结果目标不匹配');identity(result.job_id,job);text(result.turn_id,128);if(!executionStates.includes(result.state))throw Error('执行结果状态无效');}
  }
  if(row.error!==null&&row.error!==undefined&&typeof row.error!=='string')object(row.error);return row;
}
async function jsonResponse(response){
  if(!(response.headers.get('content-type')||'').toLowerCase().startsWith('application/json'))throw Error('服务未返回JSON');
  const stream=response.body&&response.body.getReader();if(!stream)throw Error('服务响应不可有界读取');
  const chunks=[];let size=0;
  try{while(true){const next=await stream.read();if(next.done)break;size+=next.value.byteLength;
    if(size>5*1024*1024){await stream.cancel();throw Error('服务响应超过读取上限');}chunks.push(next.value);}}
  finally{stream.releaseLock();}
  const bytes=new Uint8Array(size);let offset=0;chunks.forEach(chunk=>{bytes.set(chunk,offset);offset+=chunk.byteLength;});
  return object(JSON.parse(decoder.decode(bytes)));
}
function transport(){const controller=new AbortController();controller.credential=credential;return controller;}
async function request(path,context,controller,original=null){
  if(controller.credential!==token||!current())throw Error('连接变化，原请求已停止。');
  const headers={Authorization:'Bearer '+controller.credential};if(context)headers['X-ABR-Workspace-Context']=context;
  const options={headers,signal:controller.signal,credentials:'omit',redirect:'error',mode:'same-origin',cache:'no-store'};
  if(original){headers['Content-Type']='application/json';headers['Idempotency-Key']=original.key;options.method='POST';options.body=original.body;}
  const response=await fetch(prefix+path,options);
  if(response.status===401||response.status===403){const denied=Error('控制认证失效，请重新连接');denied.denied=true;throw denied;}
  const envelope=await jsonResponse(response);
  if(envelope.error&&envelope.error.code==='context_changed'){const changed=Error('执行上下文已变化');changed.contextChanged=true;throw changed;}
  if(!response.ok&&!original){const failure=Error(response.status===404?'服务未找到该回执，提交结果仍未知':'控制读取失败 HTTP '+response.status);failure.status=response.status;throw failure;}
  if(!Object.prototype.hasOwnProperty.call(envelope,'data')){
    if(original&&envelope.error&&envelope.error.code==='request_key_conflict'){const conflict=Error('原 key 已绑定其它正文，不能用旧回执确认本页提交');conflict.keyConflict=true;throw conflict;}
    const safeCodes=['request_capacity','control_closed','invalid_request','session_unavailable','session_conflict','job_conflict'];
    if(original&&envelope.invocation_started===false&&envelope.context===original.context&&envelope.error&&safeCodes.includes(envelope.error.code)){
      const rejected=Error(typeof envelope.error.message==='string'?envelope.error.message:'请求在执行前被拒绝');rejected.notInvoked=true;throw rejected;
    }
    throw Error('服务缺少结构化结果');
  }
  return {data:envelope.data,status:response.status};
}
function abortRead(){sequence++;if(reader)reader.abort();reader=null;reading=false;invalidateExport();}
function forget(reason,clearCredential=false){
  if(uncertain||cancelUncertain)lostRisk=true;abortRead();invalidateDraftFiles();if(writer)writer.abort();writer=null;writing=false;
  cfg=null;sessions=[];selected='';detail=null;recentReceipts=[];lastReceipt=null;uncertain=null;cancelUncertain=null;acceptedAt=0;optionsStamp='';cancelSuppressed='';conflicts.clear();
  ui.name.value='';ui.prompt.value='';ui.confirm.checked=false;resetCloseConsent();closeSuppressed=null;problem=reason||'';feedback=lostRisk?'先前有未确认提交，原服务仍可能继续处理；此页面不会跨上下文重放。':'';
  if(clearCredential)credential='';renderCurrent();render();
}
function deny(){
  forget('认证失效，控制数据与草稿已清除。',true);token='';connected=false;authBlocked=true;stopPolling();
  requestVersion++;if(pending)pending.abort();pending=null;busy=false;
  clearView('认证失效，旧记录已清除。');noteDenied('控制入口认证失效');
}
function current(){return active&&connected&&!authBlocked&&token&&credential===token&&typeof document!=='undefined'&&document.visibilityState!=='hidden';}
function cryptoReady(){return typeof crypto!=='undefined'&&crypto.subtle&&typeof crypto.subtle.digest==='function'&&typeof crypto.getRandomValues==='function';}
function fresh(){return cryptoReady()&&current()&&cfg&&cfg.enabled&&sameSource()&&acceptedAt>0&&clock()-acceptedAt<15000;}
function canOperate(){return fresh()&&!reading&&!writing&&!uncertain&&!cancelUncertain;}
function canCancel(){return fresh()&&!reading&&!writing&&!cancelUncertain&&!!activeTurn()&&detail.can_cancel===true&&detail.active_job_id!==cancelSuppressed;}
function canReconcile(value){return fresh()&&!reading&&!writing&&!!value&&!conflicts.has(value.key)&&value.context===cfg.context&&value.credential===credential;}
function retain(value){if(value.action==='cancel')cancelUncertain=value;else uncertain=value;}
function release(value){if(value.action==='cancel'){if(cancelUncertain&&cancelUncertain.key===value.key)cancelUncertain=null;}
  else if(uncertain&&uncertain.key===value.key)uncertain=null;}
async function readRetained(value,controller){
  if(!value||conflicts.has(value.key)||!cfg||value.context!==cfg.context)return null;
  try{return {value,record:receipt((await request('/requests/'+encodeURIComponent(value.key),cfg.context,controller)).data,value)};}
  catch(error){if(error.status===404)return null;throw error;}
}
function applyDetail(value){
  if(cancelSuppressed&&value.active_job_id!==cancelSuppressed)cancelSuppressed='';
  if(!detail||detail.session_id!==value.session_id||detail.active_job_id!==value.active_job_id)ui.confirm.checked=false;
  detail=value;observeClose(value);renderCurrent();
}
function applyReceipt(value,original){
  lastReceipt=value;
  if(value.status==='pending'||value.status==='unknown'){retain(original);feedback='原操作尚未确认，新操作保持锁定。';return;}
  release(original);
  if(value.status==='failed'){problem='请求已记录失败；失败不表示代码或外部写入已回滚。';return;}
  if(value.action==='cancel'){ui.confirm.checked=false;cancelSuppressed=JSON.parse(original.body).expected_job_id;}
  problem='';feedback=value.action==='create'?'会话已创建，尚未发送指令。':value.action==='send'?'指令请求已受理，等待执行结果。':'取消请求已受理，等待执行者终态。';
  if(value.action==='close')acceptedClose(value,original);
  if(value.action==='create'){
    if(!original.selection&&!selected&&navigation===original.navigation&&edits===original.edits&&ui.prompt.value===original.draft){selected=value.result.session_id;detail=null;renderCurrent();}
    else feedback='新会话 '+value.result.session_id+' 已创建，尚未发送指令；保留当前查看与草稿，请从会话列表选择新会话。';
  }
  if(value.action==='send'&&selected===original.selection&&selected===original.target&&cfg&&cfg.context===original.context&&navigation===original.navigation&&edits===original.edits&&ui.prompt.value===original.prompt)ui.prompt.value='';
}
async function refresh(){
  if(!active||!connected||authBlocked||!token||writing)return;
  if(credential&&credential!==token)forget('访问凭据变化，旧控制数据已清除。',true);
  credential=token;abortRead();const version=sequence,chosen=source.value,selectedBefore=selected,captured=credential;
  const controller=transport();reader=controller;reading=true;render();
  const timer=setTimeout(()=>controller.abort(),15000);
  try{
    const incoming=configuration((await request('/context','',controller)).data);
    if(version!==sequence||captured!==token||!current()||chosen!==source.value)return;
    if(cfg&&configStamp(cfg)!==configStamp(incoming)){forget('执行上下文变化，旧请求不会跨服务重放。');credential=captured;cfg=incoming;render();return;}
    cfg=incoming;if(!cfg.enabled){sessions=[];detail=null;recentReceipts=[];renderCurrent();acceptedAt=0;return;}
    const list=(await request('/sessions',cfg.context,controller)).data;
    if(!Array.isArray(list)||list.length>(cfg.capacity?cfg.capacity.retained_limit:cfg.limits.sessions))throw Error('受管会话列表超限');
    const next=list.map(summary);if(new Set(next.map(row=>row.session_id)).size!==next.length)throw Error('会话身份重复');
    let nextDetail=null;if(selectedBefore&&next.some(row=>row.session_id===selectedBefore))nextDetail=sessionDetail((await request('/sessions/'+encodeURIComponent(selectedBefore),cfg.context,controller)).data,selectedBefore);
    const records=(await request('/requests',cfg.context,controller)).data;
    if(!Array.isArray(records)||records.length>20)throw Error('请求记录窗口超限');const receipts=records.map(row=>receipt(row));
    const resolved=await Promise.all([readRetained(uncertain,controller),readRetained(cancelUncertain,controller)]);
    const closing=configuration((await request('/context','',controller)).data);
    if(version!==sequence||captured!==token||!current()||chosen!==source.value||selectedBefore!==selected)return;
    if(configStamp(closing)!==configStamp(cfg)){forget('执行上下文变化，旧请求和草稿已清除。');return;}
    cfg=closing;sessions=next;recentReceipts=receipts;acceptedAt=clock();problem='';
    if(nextDetail){applyDetail(nextDetail);exportObservation={generation:sequence,context:cfg.context,credential,source:chosen,session:selected,observed_at:new Date().toISOString()};}
    else{detail=null;if(selectedBefore)selected='';renderCurrent();}
    resolved.forEach(item=>{if(item)applyReceipt(item.record,item.value);});
  }catch(error){
    if(version!==sequence||captured!==token)return;
    if(error.denied){deny();return;}
    if(error.contextChanged){forget('执行上下文变化，旧请求和草稿已清除。');return;}
    acceptedAt=0;sessions=[];detail=null;recentReceipts=[];optionsStamp='';renderCurrent();problem=error.message||'控制状态读取失败；暂不可操作。';
  }finally{clearTimeout(timer);if(version===sequence){reader=null;reading=false;render();}}
}
function newKey(){
  if(typeof crypto==='undefined'||typeof crypto.getRandomValues!=='function')throw Error('浏览器缺少安全随机标识，不能提交');
  const bytes=new Uint8Array(16);crypto.getRandomValues(bytes);return 'wc-'+Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
}
function original(action){
  if(!(action==='cancel'?canCancel():canOperate()))throw Error('请先核对当前项目、会话与未决操作');
  let target='',path='/sessions',body,prompt='';
  if(action==='create'){inputText(ui.name.value,128,'会话名称');body={name:ui.name.value};}
  else{
    if(!detail||detail.session_id!==selected||ui.session.value!==selected||!sessions.some(row=>row.session_id===selected))throw Error('所选会话尚未核对');
    target=selected;path='/sessions/'+encodeURIComponent(target)+(action==='send'?'/turn':'/'+action);
    if(action==='send'){prompt=inputText(ui.prompt.value,16384,'指令',false);if(!prompt.trim()||detail.can_send!==true)throw Error('当前会话不能发送指令');body={prompt};}
    else if(action==='close')body=closeBody();
    else{if(!activeTurn()||!ui.confirm.checked)throw Error('请先确认当前已绑定的活动轮次');body={expected_job_id:detail.active_job_id};}
  }
  const encoded=JSON.stringify(body);if(encoder.encode(encoded).length>20*1024)throw Error('请求 JSON 超过 20480 UTF-8 字节，尚未发送，原稿已保留。');
  return Object.freeze({action,target,path,body:encoded,key:newKey(),context:cfg.context,credential,selection:selected,prompt,navigation,edits,draft:ui.prompt.value});
}
async function submit(originalValue){
  if(!current()||!cfg||originalValue.context!==cfg.context||originalValue.credential!==credential||!sameSource())return;
  abortRead();writing=true;problem='';feedback='正在固定原操作并核对提交结果。';render();
  const controller=transport();writer=controller;const captured=credential,context=originalValue.context,chosen=source.value;
  const timer=setTimeout(()=>controller.abort(),15000);let value=originalValue,posted=false;
  try{
    if(!cryptoReady())throw Error('当前浏览器缺少安全摘要能力，尚未发送。请使用本机回环或HTTPS安全上下文。');
    if(!value.body_sha256){const digest=await crypto.subtle.digest('SHA-256',encoder.encode(value.body));
      value=Object.freeze({...value,body_sha256:Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('')});}
    if(controller.signal.aborted||writer!==controller||!fresh()||!cfg||context!==cfg.context||captured!==token||chosen!==source.value||selected!==value.selection||ui.session.value!==selected)throw Error('准备期间目标或连接已变化，尚未发送。');
    if(value.action==='close'&&(navigation!==value.navigation||edits!==value.edits||ui.prompt.value!==value.draft||
      !detail||detail.last_job_id!==JSON.parse(value.body).expected_last_job_id))throw Error('关闭确认期间会话或草稿已变化，尚未发送。');
    retain(value);posted=true;if(value.action==='close')resetCloseConsent();
    const response=await request(value.path,context,controller,value);
    const result=receipt(response.data,value);if(response.status!==result.http_status)throw Error('回执HTTP状态不匹配');
    if(writer!==controller||!current()||captured!==token||!cfg||context!==cfg.context||chosen!==source.value)return;
    const closing=configuration((await request('/context','',controller)).data);
    if(writer!==controller||!current()||captured!==token||!cfg||!sameSource())return;
    if(configStamp(closing)!==configStamp(cfg)){forget('执行上下文变化，旧请求和草稿已清除。');return;}
    applyReceipt(result,value);
  }catch(error){
    if(writer!==controller||captured!==token||!active)return;
    if(error.denied){deny();return;}
    if(error.contextChanged){forget('执行上下文变化，旧请求和草稿已清除。');return;}
    if(error.keyConflict)conflicts.add(value.key);
    if(error.notInvoked){release(value);problem='请求未进入执行：'+error.message;feedback='请求未进入执行：'+error.message+'；现有执行与其它未决请求保持不变。';return;}
    problem=posted?'提交结果未知：'+(error.message||'网络中断')+'。请核对原请求，勿重建请求重试。':error.message||'准备未完成，尚未发送。';
  }finally{clearTimeout(timer);if(writer===controller){writer=null;writing=false;render();void refresh();}}
}
async function lookup(value){
  if(!canReconcile(value))return;const context=cfg.context,captured=credential;
  abortRead();reading=true;render();const controller=transport();reader=controller;const version=sequence;
  const timer=setTimeout(()=>controller.abort(),15000);
  try{const record=receipt((await request('/requests/'+encodeURIComponent(value.key),context,controller)).data,value);
    const closing=configuration((await request('/context','',controller)).data);
    if(version!==sequence||captured!==token||!current()||!cfg||!sameSource())return;
    if(configStamp(cfg)!==configStamp(closing)){forget('执行上下文变化，旧请求和草稿已清除。');return;}
    applyReceipt(record,value);problem='';
  }catch(error){if(version!==sequence||captured!==token)return;if(error.denied){deny();return;}if(error.contextChanged){forget('执行上下文变化，旧请求和草稿已清除。');return;}problem=error.message||'原请求仍未核对';}
  finally{clearTimeout(timer);if(version===sequence){reader=null;reading=false;render();void refresh();}}
}
function act(action){try{void submit(original(action));}catch(error){problem=error.message;render();}}
function scopeChanged(){
  navigation++;invalidateDraftFiles();
  abortRead();if(writer)writer.abort();ui.prompt.value='';ui.name.value='';ui.confirm.checked=false;detail=null;acceptedAt=0;problem='';renderCurrent();render();
  if(active&&connected&&!authBlocked)void refresh();
}
function host(kind){
  if(kind==='credential'){active=true;forget('正在核对新连接的执行范围。',true);}
  else if(kind==='scope')scopeChanged();
  else if(kind==='denied'){forget('认证失败，控制数据与草稿已清除。',true);}
  else if(kind==='unavailable'){abortRead();acceptedAt=0;detail=null;sessions=[];recentReceipts=[];optionsStamp='';problem='任务中心连接不可用，控制已暂停。';renderCurrent();render();}
  else if(kind==='tasks')void refresh();
}
function draft(task){
  if(!canOperate()||!task||task.source_id!==cfg.source_id||typeof task.title!=='string')return false;
  try{const next=ui.prompt.value?ui.prompt.value+'\n\n'+task.title:task.title;inputText(next,16384,'追加后的指令',false);ui.prompt.value=next;edits++;feedback='已把当前可见的脱敏摘要追加为新指令；请补充目标与验收。尚未发送，不恢复或重放原任务。';render();ui.prompt.focus();ui.prompt.scrollIntoView({block:'center'});return true;}
  catch(error){problem=error.message;render();return false;}
}
function ownedBridgeBlocked(){
  if(writing||uncertain||cancelUncertain)return '存在写入或未决操作，未切换会话；原目标、正文和 key 均保留。';
  if(ui.prompt.value!==''||draftRead||draftPreviewTarget||!draftUI.box.hidden)return '存在未发送草稿或导入预览，未切换会话；请先保存或明确处理草稿。';
  if(!current()||!cryptoReady())return '当前连接尚未核对，未切换会话。';return '';
}
function ownedBridgeMatches(target){
  return !!target&&typeof target==='object'&&contextPatternForOwned(target.context)&&
    /^src-[a-f0-9]{24}$/.test(target.source_id)&&typeof target.workspace==='string'&&mb.test(target.session_id)&&
    /^job-[a-f0-9]{32}$/.test(target.job_id)&&(!source.value||source.value===target.source_id)&&
    (!cfg||cfg.enabled&&cfg.context===target.context&&cfg.source_id===target.source_id&&cfg.workspace===target.workspace);
}
function contextPatternForOwned(value){return typeof value==='string'&&/^[a-f0-9]{64}$/.test(value);}
async function openOwnedTask(target,signal){
  const refused=(message,contextChanged=false)=>({opened:false,message,contextChanged});let blocked=ownedBridgeBlocked();
  if(blocked)return refused(blocked);if(!ownedBridgeMatches(target)||signal&&signal.aborted)return refused('任务所属范围已经变化，未切换会话。');
  const captured={credential,choice:source.value,selection:selected,navigation,edits},controller=transport();
  const cancel=()=>controller.abort();if(signal)signal.addEventListener('abort',cancel,{once:true});
  const timer=setTimeout(cancel,15000);
  const unchanged=()=>!controller.signal.aborted&&!ownedBridgeBlocked()&&ownedBridgeMatches(target)&&
    captured.credential===credential&&captured.credential===token&&captured.choice===source.value&&captured.selection===selected&&captured.navigation===navigation&&captured.edits===edits;
  try{
    const incoming=configuration((await request('/context','',controller)).data);
    if(!unchanged())return refused('核对期间会话或读取范围变化，未切换会话。');
    if(!incoming.enabled||incoming.context!==target.context||incoming.source_id!==target.source_id||incoming.workspace!==target.workspace)return refused('服务上下文已经变化，未切换会话。',true);
    const rows=(await request('/sessions',incoming.context,controller)).data;
    if(!Array.isArray(rows)||rows.length>(incoming.capacity?incoming.capacity.retained_limit:incoming.limits.sessions))throw Error('受管会话窗口无效');
    const next=rows.map(summary);if(new Set(next.map(row=>row.session_id)).size!==next.length||next.filter(row=>row.session_id===target.session_id).length!==1)return refused('所属会话已移出当前服务窗口，未切换到其它会话。');
    const closing=configuration((await request('/context','',controller)).data);
    if(!unchanged())return refused('核对期间会话或读取范围变化，未切换会话。');
    if(configStamp(incoming)!==configStamp(closing))return refused('服务上下文已经变化，未切换会话。',true);
    abortRead();navigation++;invalidateDraftFiles();resetCloseConsent();ui.confirm.checked=false;
    cfg=closing;sessions=next;selected=target.session_id;detail=null;optionsStamp='';acceptedAt=clock();problem='';
    feedback='已打开所属会话的当前管理现场。原任务 '+target.job_id+' 可能已非当前活动任务；取消前须核对当前显示的任务 ID。';
    ui.box.open=true;renderCurrent();render();void refresh();
    if(typeof panel.scrollIntoView==='function')panel.scrollIntoView({block:'start'});
    return {opened:true,message:feedback};
  }catch(error){if(error.denied)deny();return refused(error.message||'会话核对不可用，未切换会话。',!!error.contextChanged);}
  finally{clearTimeout(timer);if(signal)signal.removeEventListener('abort',cancel);}
}
$('wc-create-form').addEventListener('submit',event=>{event.preventDefault();act('create');});
$('wc-send-form').addEventListener('submit',event=>{event.preventDefault();act('send');});
ui.prompt.addEventListener('input',()=>{edits++;resetCloseConsent();render();});
ui.cancel.addEventListener('click',()=>act('cancel'));ui.confirm.addEventListener('change',render);
ui.refresh.addEventListener('click',()=>void refresh());ui.lookup.addEventListener('click',()=>void lookup(uncertain));
ui.retry.addEventListener('click',()=>{if(canReconcile(uncertain)&&uncertain.action!=='close')void submit(uncertain);});
ui.cancelLookup.addEventListener('click',()=>void lookup(cancelUncertain));
ui.cancelRetry.addEventListener('click',()=>{if(canReconcile(cancelUncertain))void submit(cancelUncertain);});
function changeSelectedSession(){if(writing)return;navigation++;invalidateDraftFiles();selected=ui.session.value;ui.prompt.value='';ui.confirm.checked=false;detail=null;renderCurrent();void refresh();}
ui.session.addEventListener('change',changeSelectedSession);
if(typeof window!=='undefined'&&window.addEventListener)window.addEventListener('pagehide',()=>{
  active=false;forget('页面已离开，控制数据已清除。',true);token='';connected=false;authBlocked=true;stopPolling();requestVersion++;
  if(pending)pending.abort();pending=null;busy=false;clearView('页面已离开，请重新连接。');noteDenied('页面已离开');
});
__LIFECYCLE_SCRIPT__
__EXPORT_SCRIPT__
__DRAFT_SCRIPT__
__CONTROL_VIEW__
function draftButton(button,sourceId){draftControl=button?{button,sourceId}:null;render();}
render();return {host,draft,draftButton,openOwnedTask,historyDraftBridge};
})();
""".replace('__LIFECYCLE_SCRIPT__', LIFECYCLE_SCRIPT).replace('__EXPORT_SCRIPT__', EXPORT_SCRIPT).replace('__DRAFT_SCRIPT__', DRAFT_SCRIPT).replace('__CONTROL_VIEW__', CONTROL_VIEW)
