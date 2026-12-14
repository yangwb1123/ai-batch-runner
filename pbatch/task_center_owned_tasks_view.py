"""Read-only task metadata and explicit job observations for this service only."""

OWNED_TASKS_MARKUP = """
<section id="owned-tasks" aria-label="本服务任务" tabindex="-1">
<h2>本服务任务</h2>
<p class="note">查看当前服务持有的活动任务和保留轮次。此处是有界内存窗口，重启后不恢复，不计入上方账本任务总数。</p>
<p id="owned-tasks-scope" class="note"></p>
<div class="owned-task-tools">
<label>任务范围 <select id="owned-tasks-filter" disabled><option value="all">全部保留任务</option><option value="current">当前活动任务</option><option value="history">历史终态任务</option><option value="unknown">状态未知</option></select></label>
<label>在本次元数据中查找 <input id="owned-tasks-search" maxlength="256" autocomplete="off" placeholder="会话名称、任务或轮次 ID" disabled></label>
<button id="owned-tasks-refresh" type="button" disabled>刷新本服务任务</button>
</div>
<p id="owned-tasks-count" class="note">尚未读取本服务任务。</p>
<p id="owned-tasks-note" role="status">连接后核对固定工作区与服务上下文。</p>
<div id="owned-tasks-list"></div>
<section id="owned-task-observation" hidden aria-label="指定任务的已读结果">
<h3 id="owned-task-title"></h3><p id="owned-task-meta" class="note"></p>
<h4>指令摘录</h4><pre id="owned-task-prompt"></pre>
<h4>已记录回复片段</h4><pre id="owned-task-text" tabindex="0"></pre>
<h4>已记录原因</h4><pre id="owned-task-reason"></pre>
<button id="owned-task-clear" type="button">清除当前任务结果</button>
</section></section>
"""

OWNED_TASKS_STYLE = """
#owned-tasks{margin:1rem 0;padding:1rem;border:1px solid #bbb;border-radius:.6rem;min-width:0;overflow-wrap:anywhere;scroll-margin-top:.5rem}
#owned-tasks-scope,#owned-tasks-note,#owned-task-meta{white-space:pre-wrap}
.owned-task-tools{display:flex;flex-wrap:wrap;align-items:end;gap:.4rem 1rem}
.owned-task-tools label{display:flex;flex-direction:column;min-width:0;max-width:100%}
#owned-tasks-search{font:inherit;padding:.5rem;box-sizing:border-box;max-width:100%;width:22rem}
#owned-tasks-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,22rem),1fr));gap:.6rem}
.owned-task-card{padding:.75rem;border:1px solid #ddd;border-radius:.4rem;min-width:0}
.owned-task-card p{white-space:pre-wrap;margin:.4rem 0}.owned-task-card h3{font-size:1.05rem;margin:.2rem 0 .6rem}
#owned-task-observation{margin-top:1rem;border-top:1px solid #bbb}#owned-task-observation pre{max-height:28rem;overflow:auto}
@media(max-width:600px){#owned-tasks{padding:.65rem}.owned-task-tools{display:block}.owned-task-tools label{margin:.5rem 0}#owned-tasks-search{width:100%}}
"""

OWNED_TASKS_SCRIPT = r"""
ownedTasks=(()=>{
'use strict';
const ids=['owned-tasks','owned-tasks-scope','owned-tasks-filter','owned-tasks-search','owned-tasks-refresh',
  'owned-tasks-count','owned-tasks-note','owned-tasks-list','owned-task-observation','owned-task-title',
  'owned-task-meta','owned-task-prompt','owned-task-text','owned-task-reason','owned-task-clear'];
const [panel,scope,filter,search,refreshButton,countNote,note,list,observation,title,meta,prompt,body,reason,clearButton]=ids.map(id=>$(id));
const empty={host:()=>{},sync:()=>{}};
if(ids.some(id=>!$(id)))return empty;
function capable(){return typeof TextEncoder!=='undefined'&&typeof TextDecoder!=='undefined'&&typeof AbortController!=='undefined'&&
  typeof workspaceControl.openOwnedTask==='function'&&typeof crypto!=='undefined'&&crypto.subtle&&typeof crypto.subtle.digest==='function'&&typeof crypto.getRandomValues==='function';}
if(!capable()){
  list.replaceChildren();scope.textContent='';observation.hidden=true;[title,meta,prompt,body,reason].forEach(item=>{item.textContent='';});
  refreshButton.disabled=true;filter.disabled=true;search.disabled=true;countNote.textContent='尚未读取本服务任务。';
  note.textContent='浏览器缺少当前服务管理能力；旧任务和结果已清除，账本仍可只读查看。本服务任务请使用本机回环或支持安全摘要的 HTTPS 浏览器。';return empty;
}
const encoder=new TextEncoder(),decoder=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true});
const prefix='/api/workspace-control',schema='abr.workspace-tasks.v1';
const sessionPattern=/^mb-[A-Za-z0-9_-]{8,80}$/,jobPattern=/^job-[a-f0-9]{32}$/;
const sourcePattern=/^src-[a-f0-9]{24}$/,contextPattern=/^[a-f0-9]{64}$/;
const rowFields=['session_id','name','job_id','turn_id','state','created_at','completed_at','origin'];
const states={queued:'已排队',running:'运行中',interrupting:'取消请求处理中',completed:'已记录完成',failed:'已记录失败',cancelled:'已记录取消终态',unknown:'结果未知'};
const errors={task_busy:'任务元数据正忙，请稍后刷新；当前数据已清除。',invalid_task_snapshot:'本服务任务记录无法核对，当前数据已清除。',
  task_not_found:'指定会话或任务已移出当前服务窗口，未改读其它任务。',task_secret:'任务记录包含当前访问凭据，服务已拒绝返回；此处私有数据已清除。',
  context_changed:'服务执行上下文已经变化，请重新核对。',control_disabled:'当前服务未启用会话管理，请使用 abr web --control。'};
let cfg=null,catalog=null,snapshot=null,ready=false,active=true,generation=0,reader=null,reading=false,working=false;
let credential='',choice='',query='',range='all',acceptedAt=0;
const cards=new Map(),admitted=new Map();
function fail(){throw Error('任务响应或当前读取范围无法核对；旧数据已清除。');}
function object(value){if(!value||typeof value!=='object'||Array.isArray(value))fail();return value;}
function value(row,key){const item=Object.getOwnPropertyDescriptor(object(row),key);if(!item||!Object.prototype.hasOwnProperty.call(item,'value'))fail();return item.value;}
function keys(row,names){if(Object.keys(object(row)).length!==names.length||names.some(name=>!Object.prototype.hasOwnProperty.call(row,name)))fail();}
function text(input,maximum){
  if(typeof input!=='string'||input.length>maximum)fail();const bytes=encoder.encode(input);
  if(bytes.length>maximum||decoder.decode(bytes)!==input||token&&input.includes(token))fail();return input;
}
function integer(input,maximum=Number.MAX_SAFE_INTEGER){if(!Number.isSafeInteger(input)||input<0||input>maximum)fail();return input;}
function identity(input,pattern){text(input,128);if(!pattern.test(input))fail();return input;}
function timestamp(input){return input===null?null:text(input,128);}
function shown(input){return input===null||input===''?'未追踪':String(input);}
function node(tag,label){const item=document.createElement(tag);if(label!==undefined)item.textContent=label;return item;}
function visible(){return active&&connected&&!authBlocked&&!!token&&document.visibilityState!=='hidden';}
function rowKey(row){return JSON.stringify([row.session_id,row.job_id]);}
function rowStamp(row){return JSON.stringify(rowFields.map(key=>row[key]));}
function scopeStamp(current=cfg){return current?JSON.stringify([credential,choice,current.context,current.source_id,current.workspace]):'';}
function stop(){generation++;if(reader)reader.abort();reader=null;reading=false;working=false;}
function erase(){snapshot=null;observation.hidden=true;title.textContent='';meta.textContent='';prompt.textContent='';body.textContent='';reason.textContent='';}
function discardData(message,reset=false){
  stop();cfg=null;catalog=null;ready=false;acceptedAt=0;cards.clear();admitted.clear();list.replaceChildren();scope.textContent='';erase();
  countNote.textContent='尚未读取本服务任务。';note.textContent=message||'本服务任务当前不可用。';
  if(reset){query='';range='all';search.value='';filter.value='all';}
}
function clearData(message,reset=false){discardData(message,reset);controls();}
function context(row){
  object(row);if(value(row,'enabled')===false)return null;if(value(row,'enabled')!==true)fail();
  return {context:identity(value(row,'context'),contextPattern),source_id:identity(value(row,'source_id'),sourcePattern),workspace:text(value(row,'workspace'),4096)};
}
function sameContext(a,b){return !!a&&!!b&&a.context===b.context&&a.source_id===b.source_id&&a.workspace===b.workspace;}
function envelope(row,current){
  if(value(row,'schema')!==schema||value(row,'context')!==current.context||value(row,'source_id')!==current.source_id||
    value(row,'window_only')!==true||value(row,'persistent')!==false||value(row,'grants_execution')!==false)fail();
}
function task(row){
  keys(row,rowFields);const result={session_id:identity(value(row,'session_id'),sessionPattern),name:text(value(row,'name'),512),
    job_id:identity(value(row,'job_id'),jobPattern),turn_id:text(value(row,'turn_id'),128),state:text(value(row,'state'),128),
    created_at:timestamp(value(row,'created_at')),completed_at:timestamp(value(row,'completed_at')),origin:text(value(row,'origin'),128)};
  if(!Object.prototype.hasOwnProperty.call(states,result.state)||!['active','retained_turn'].includes(result.origin)||result.origin==='active'&&result.completed_at!==null)fail();
  return result;
}
function metadata(row,current){
  keys(row,['schema','context','source_id','window_only','persistent','grants_execution','coverage','tasks','returned_count']);envelope(row,current);
  const coverage=value(row,'coverage');keys(coverage,['retained_sessions','retired_sessions','session_limit','turns_per_session_limit','max_tasks','omitted_turns']);
  integer(value(coverage,'retained_sessions'),8);integer(value(coverage,'retired_sessions'));
  if(value(coverage,'session_limit')!==8||value(coverage,'turns_per_session_limit')!==64||value(coverage,'max_tasks')!==520||value(coverage,'omitted_turns')!==null)fail();
  const rows=value(row,'tasks');if(!Array.isArray(rows)||rows.length>520||integer(value(row,'returned_count'),520)!==rows.length||rows.length>coverage.retained_sessions*65)fail();
  const result=rows.map(task),seen=new Set();result.forEach(item=>{const key=rowKey(item);if(seen.has(key))fail();seen.add(key);});
  return {coverage,tasks:result};
}
function observed(row,current,card){
  keys(row,['schema','context','source_id','window_only','persistent','grants_execution','task','prompt_excerpt','prompt_is_excerpt','text','text_truncated','text_is_excerpt','reason','observed_at','reply_byte_limit']);
  envelope(row,current);const item=task(value(row,'task'));
  if(rowKey(item)!==card.key||rowStamp(item)!==card.stamp||value(row,'prompt_is_excerpt')!==true||value(row,'text_is_excerpt')!==true||
    value(row,'reply_byte_limit')!==16384||typeof value(row,'text_truncated')!=='boolean')fail();
  return {task:item,prompt:text(value(row,'prompt_excerpt'),1024),text:text(value(row,'text'),16384),reason:text(value(row,'reason'),1024),
    truncated:value(row,'text_truncated'),at:text(value(row,'observed_at'),128)};
}
async function json(response){
  if(!(response.headers.get('content-type')||'').toLowerCase().startsWith('application/json'))fail();
  const stream=response.body&&response.body.getReader();if(!stream)fail();const chunks=[];let size=0;
  try{while(true){const item=await stream.read();if(item.done)break;size+=item.value.byteLength;if(size>1048576){await stream.cancel();fail();}chunks.push(item.value);}}
  finally{stream.releaseLock();}
  const bytes=new Uint8Array(size);let offset=0;chunks.forEach(chunk=>{bytes.set(chunk,offset);offset+=chunk.byteLength;});return object(JSON.parse(decoder.decode(bytes)));
}
async function request(path,current,controller){
  const headers={Authorization:'Bearer '+credential};if(current)headers['X-ABR-Workspace-Context']=current.context;
  const response=await fetch(prefix+path,{headers,signal:controller.signal,credentials:'omit',redirect:'error',mode:'same-origin',cache:'no-store'});
  if(response.status===401){const error=Error('认证失效，旧任务与结果已清除。');error.auth=true;throw error;}
  const row=await json(response);
  if(!response.ok){keys(row,['error']);const detail=value(row,'error');keys(detail,['code','message']);
    const code=text(value(detail,'code'),128);text(value(detail,'message'),2048);const error=Error(errors[code]||'本服务任务读取失败（HTTP '+response.status+'），旧数据已清除。');
    error.auth=response.status===403&&code==='authorization_required';throw error;}
  if(response.status!==200)fail();keys(row,['data']);return value(row,'data');
}
function deny(){
  clearData('认证失效，旧任务与结果已清除。',true);token='';connected=false;authBlocked=true;stopPolling();requestVersion++;
  if(pending)pending.abort();pending=null;busy=false;clearView('认证失败，旧任务与结果已清除。');noteDenied('本服务任务认证失效');
}
function still(version,captured,chosen){return version===generation&&visible()&&capable()&&token===captured&&source.value===chosen&&credential===captured&&choice===chosen;}
function usable(){return visible()&&capable()&&ready&&!!cfg&&!!catalog&&credential===token&&choice===source.value&&(!choice||choice===cfg.source_id)&&Date.now()-acceptedAt<15000;}
function validCard(card){
  return usable()&&!reading&&!working&&cards.get(card.key)===card&&admitted.get(card.key)===card.row&&card.scope===scopeStamp()&&
    Array.from(list.children).includes(card.element)&&Array.from(card.element.children).includes(card.result)&&Array.from(card.element.children).includes(card.open);
}
function controls(){
  if(!capable()){discardData('浏览器的安全管理能力当前不可用，旧任务和结果已清除；账本仍可只读查看。',true);
    refreshButton.disabled=true;filter.disabled=true;search.disabled=true;return;}
  refreshButton.disabled=!visible()||reading||working;filter.disabled=!usable()||working;search.disabled=filter.disabled;
  cards.forEach(card=>{const valid=validCard(card);card.result.disabled=!valid;card.open.disabled=!valid||typeof workspaceControl.openOwnedTask!=='function';});
}
function matches(row){
  if(range==='current'&&!['queued','running','interrupting'].includes(row.state)||range==='history'&&!['completed','failed','cancelled'].includes(row.state)||range==='unknown'&&row.state!=='unknown')return false;
  return !query||[row.name,row.session_id,row.job_id,row.turn_id,row.state,row.created_at,row.completed_at].join('\n').toLocaleLowerCase().includes(query.toLocaleLowerCase());
}
function createCard(row){
  const element=node('article'),heading=node('h3'),fields=node('p'),timing=node('p'),result=node('button','查看任务结果'),open=node('button','打开所属会话');
  element.className='owned-task-card';result.className='owned-task-result';open.className='owned-task-session';result.type=open.type='button';
  element.append(heading,fields,timing,result,open);const card={key:rowKey(row),row,element,heading,fields,timing,result,open,stamp:rowStamp(row),scope:scopeStamp()};
  result.addEventListener('click',()=>void readResult(card));open.addEventListener('click',()=>void openSession(card));return card;
}
function renderRows(){
  if(!catalog)return;const retained=new Set(catalog.tasks.map(rowKey));
  for(const [key,card] of cards){if(!retained.has(key)){card.element.remove();cards.delete(key);}}
  const selectedRows=catalog.tasks.filter(matches),elements=[];
  catalog.tasks.forEach(row=>{
    const key=rowKey(row);let card=cards.get(key);if(!card){card=createCard(row);cards.set(key,card);}
    Object.assign(card,{row,stamp:rowStamp(row),scope:scopeStamp()});card.element.dataset.sessionId=row.session_id;card.element.dataset.jobId=row.job_id;
    card.heading.textContent=row.name||row.session_id;card.fields.textContent='任务：'+row.job_id+'\n会话：'+row.session_id+'\n轮次：'+shown(row.turn_id)+
      '\n记录状态：'+states[row.state]+' · '+(row.origin==='active'?'活动任务引用（不证明有效进展）':'保留轮次（不表示目标已验收）');
    card.timing.textContent='创建：'+shown(row.created_at)+'\n结束：'+shown(row.completed_at);
  });
  selectedRows.forEach(row=>elements.push(cards.get(rowKey(row)).element));const wanted=new Set(elements),focus=document.activeElement;
  Array.from(list.children).forEach(element=>{if(!wanted.has(element))element.remove();});
  elements.forEach((element,index)=>{if(list.children[index]!==element)list.insertBefore(element,list.children[index]||null);});
  if(focus&&focus.isConnected&&wanted.has(focus.parentElement)&&document.activeElement!==focus&&typeof focus.focus==='function')focus.focus({preventScroll:true});
  countNote.textContent='本次返回 '+catalog.tasks.length+' 项；当前筛选显示 '+selectedRows.length+' 项。只在本服务本次元数据窗口中查找，不代表全部历史。';controls();
}
function renderScope(){
  scope.textContent='固定工作区：'+cfg.workspace+'\n来源：'+cfg.source_id+'\n服务上下文：'+cfg.context+
    '\n保留会话 '+catalog.coverage.retained_sessions+' / 8；已移出会话 '+catalog.coverage.retired_sessions+
    '；每会话至多保留 64 轮，另有活动任务，总上限 520 项。遗漏轮次未追踪；非持久历史，不授予执行。';
}
async function refresh(){
  if(!visible())return false;if(!capable()){controls();return false;}stop();credential=token;choice=source.value;ready=false;reading=true;controls();
  const version=generation,captured=credential,chosen=choice,controller=new AbortController();reader=controller;
  const timer=setTimeout(()=>controller.abort(),15000);note.textContent='正在核对本服务任务元数据；未自动读取指令、回复或原因。';
  try{
    const incoming=context(await request('/context',null,controller));if(!still(version,captured,chosen))return false;
    if(!incoming){clearData('当前服务仅查看账本；启用本服务任务和会话管理需显式运行 abr web --control。');return false;}
    if(chosen&&chosen!==incoming.source_id){clearData('当前筛选是其它项目；本服务任务已清除。切回固定项目或所有已接入项目后再核对。',true);return false;}
    if(cfg&&!sameContext(cfg,incoming)){erase();query='';range='all';search.value='';filter.value='all';}
    const next=metadata(await request('/tasks',incoming,controller),incoming);
    const closing=context(await request('/context',null,controller));if(!still(version,captured,chosen))return false;
    if(!sameContext(incoming,closing))fail();cfg=closing;catalog=next;admitted.clear();next.tasks.forEach(row=>admitted.set(rowKey(row),row));
    if(snapshot&&(!admitted.has(snapshot.key)||snapshot.stamp!==rowStamp(admitted.get(snapshot.key))||snapshot.scope!==scopeStamp()))erase();
    ready=true;acceptedAt=Date.now();renderScope();renderRows();
    note.textContent=snapshot?'元数据已重新核对；保留上次显式读取的同任务结果快照，未自动更新正文。':'元数据已核对；点击“查看任务结果”才读取该轮指令摘录、回复与原因。';return true;
  }catch(error){if(!still(version,captured,chosen))return false;if(error.auth){deny();return false;}clearData(error.message||'任务读取不可用，旧数据已清除。');return false;}
  finally{clearTimeout(timer);if(version===generation){reader=null;reading=false;controls();}}
}
function showObservation(value,card){
  snapshot={key:card.key,stamp:card.stamp,scope:scopeStamp(),value};title.textContent='指定任务：'+value.task.job_id;
  meta.textContent='会话 '+value.task.session_id+'\n轮次 '+shown(value.task.turn_id)+' · '+states[value.task.state]+'\n观察于 '+value.at+
    '\n这是显式读取的结果快照，未自动刷新；指令和回复均为摘录，不是完整 provider 历史，也不是目标验收。'+
    (value.truncated?'\n本次回复片段已按 16384 UTF-8 字节裁剪。':'\n本次读取未再裁剪；不能据此证明 provider 回复完整。');
  prompt.textContent=value.prompt||'（未记录指令摘录）';body.textContent=value.text||'（本次没有记录回复正文）';reason.textContent=value.reason||'（未记录原因）';
  observation.hidden=false;note.textContent='已读取指定会话、指定任务的结果；未发送、下载或执行。';
  if(typeof body.focus==='function')body.focus({preventScroll:true});if(typeof observation.scrollIntoView==='function')observation.scrollIntoView({block:'start'});
}
async function readResult(card){
  if(!validCard(card))return;const stamp=card.stamp,key=card.key,current=cfg,scopeAt=scopeStamp();stop();erase();working=true;controls();
  const version=generation,captured=credential,chosen=choice,controller=new AbortController();reader=controller;
  const timer=setTimeout(()=>controller.abort(),15000);note.textContent='正在显式读取该任务的结果片段，不改读当前或最近任务。';
  try{
    const path='/sessions/'+encodeURIComponent(card.row.session_id)+'/tasks/'+encodeURIComponent(card.row.job_id);
    const result=await request(path,current,controller);if(!still(version,captured,chosen))return;
    const closing=context(await request('/context',null,controller));if(!still(version,captured,chosen))return;
    if(!sameContext(current,closing))fail();
    if(!ready||cfg!==current||scopeAt!==scopeStamp()||cards.get(key)!==card||card.stamp!==stamp||admitted.get(key)!==card.row)fail();
    showObservation(observed(result,current,card),card);
  }catch(error){if(!still(version,captured,chosen))return;if(error.auth){deny();return;}clearData(error.message||'指定任务结果不可用，旧数据已清除。');}
  finally{clearTimeout(timer);if(version===generation){reader=null;working=false;controls();}}
}
async function openSession(card){
  if(!validCard(card)||typeof workspaceControl.openOwnedTask!=='function')return;
  const key=card.key,stamp=card.stamp,scopeAt=scopeStamp();
  if(!await refresh())return;const currentCard=cards.get(key);
  if(!currentCard||currentCard.stamp!==stamp||scopeAt!==scopeStamp()||!validCard(currentCard)){note.textContent='任务或读取范围已变化，请重新核对后再打开会话。';return;}
  const target={context:cfg.context,source_id:cfg.source_id,workspace:cfg.workspace,session_id:currentCard.row.session_id,job_id:currentCard.row.job_id};
  working=true;const version=generation,controller=new AbortController();reader=controller;controls();
  try{const result=await workspaceControl.openOwnedTask(target,controller.signal);if(version!==generation||scopeAt!==scopeStamp()||!visible())return;
    if(result&&result.contextChanged){clearData(result.message||'服务上下文变化，旧任务和结果已清除。',true);return;}
    note.textContent=result&&result.message||'会话未切换；请核对当前编辑框和未决请求。';}
  finally{if(version===generation){reader=null;working=false;controls();}}
}
function changeFilter(){
  try{const next=text(search.value,256);if(!['all','current','history','unknown'].includes(filter.value))fail();stop();erase();query=next;range=filter.value;renderRows();
    note.textContent='只筛选已返回的任务元数据，未读取正文；重新查看结果需再次点选。';}
  catch(error){note.textContent='查找文本需为 256 UTF-8 字节内的有效文本；未应用新的查找条件。';}controls();
}
function host(kind){
  if(kind==='clear'){stop();ready=false;note.textContent=snapshot?'账本正在刷新；保留上次显式读取的快照，未自动更新正文。':'账本正在刷新；未决任务读取已取消。';controls();}
  else if(kind==='tasks')void refresh();
  else if(['scope','credential','denied','unavailable','pagehide'].includes(kind)){
    if(kind==='credential')active=true;if(kind==='pagehide')active=false;clearData('读取范围或连接变化，旧任务和结果已清除。',true);
  }
}
refreshButton.addEventListener('click',()=>void refresh());filter.addEventListener('change',changeFilter);search.addEventListener('input',changeFilter);
clearButton.addEventListener('click',()=>{stop();erase();note.textContent='当前结果快照已清除；重新读取需再次点选。';controls();});
if(document.addEventListener)document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='hidden')clearData('页面已隐藏，私有任务和结果已清除。',true);});
if(typeof window!=='undefined'&&window.addEventListener)window.addEventListener('pagehide',()=>host('pagehide'));
clearData('连接后核对固定工作区与服务上下文。',true);return {host,sync:controls};
})();
"""
