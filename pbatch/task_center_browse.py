"""Memory-only task search and revision-bound navigation over admitted windows."""
from __future__ import annotations

BROWSE_STYLE = """
#task-browser-controls summary{padding:.25rem;font-size:.9rem}
#task-browser-form{display:grid;gap:.35rem;padding:.4rem;border:1px solid #ddd}
#task-browser-form label{display:block}#task-browser-form input{box-sizing:border-box;width:100%;max-width:100%;font:inherit;padding:.35rem}
#task-browser-form select{max-width:100%;margin:.1rem;padding:.35rem}
#task-browser-page{display:flex;align-items:center;gap:.25rem;margin:.2rem 0}
#task-browser-page button{white-space:nowrap;margin:.1rem;padding:.35rem}
#task-browser-position{flex:1;min-width:0;font-size:.8rem;line-height:1.2;overflow-wrap:anywhere}
#task-browser-notice,#task-browser-empty{overflow-wrap:anywhere}
#task-lifecycle{display:flex;flex-wrap:wrap;align-items:center;gap:.2rem;margin:.35rem 0}
#task-lifecycle button,#task-lifecycle a{font-size:.85rem;margin:0;padding:.25rem .4rem}
#task-lifecycle button[aria-pressed="true"]{background:#213b60;color:white;border-color:#213b60}
"""

BROWSE_MARKUP = """
<div id="task-lifecycle" role="group" aria-label="任务分类">
<button id="task-browser-all" type="button" aria-pressed="true">全部</button>
<button id="task-browser-current" type="button" aria-pressed="false">当前任务</button>
<button id="task-browser-history" type="button" aria-pressed="false">历史任务</button>
<button id="task-browser-unknown" type="button" aria-pressed="false">状态未知</button>
<a id="manage-current-project" href="#workspace-control-box">管理当前项目</a></div>
<details id="task-browser-controls"><summary id="task-browser-caption">查找任务与排序</summary>
<form id="task-browser-form">
<label>查找已接入窗口 <input id="task-browser-query" type="search" maxlength="256" autocomplete="off" placeholder="标题、项目、任务或运行 ID、模型配置"></label>
<label>原记录状态 <select id="task-browser-status"><option value="">全部状态</option></select></label>
<label>顺序 <select id="task-browser-order"><option value="newest">最近记录优先</option><option value="oldest">较早记录优先</option></select></label>
<label>每页 <select id="task-browser-limit"><option value="25">25</option><option value="50" selected>50</option><option value="100">100</option><option value="200">200</option></select></label>
<div><button type="submit" id="task-browser-apply">应用查找</button><button type="button" id="task-browser-reset">清除查找</button></div>
<p id="task-browser-applied" class="note">只在已接入的有界记录中查找；不是全量历史或目标验收。查找词最多 256 UTF-8 字节。</p>
</form></details>
<div id="task-browser-page"><button id="task-browser-previous" type="button" disabled>上一页</button><span id="task-browser-position" role="status">等待新的任务窗口</span><button id="task-browser-next" type="button" disabled>下一页</button></div>
<p id="task-browser-notice" role="status" hidden></p>
<p id="task-browser-empty" hidden>当前窗口没有匹配项，不代表历史中不存在。<button id="task-browser-empty-reset" type="button">清除查找条件</button></p>
"""

BROWSE_SCRIPT = r"""
taskBrowser=(()=>{
'use strict';
const ids=['controls','caption','form','query','status','order','limit','apply','reset','applied','previous','next','position','notice','empty','empty-reset'];
const ui={};ids.forEach(name=>{ui[name]=$('task-browser-'+name);});
const legacy={enabled:false,capture:chosen=>({path:'/api/tasks?limit=200'+(chosen?'&source='+encodeURIComponent(chosen):'')}),
  current:()=>true,admit:()=>{},publish:()=>{},host:()=>{},pending:()=>{},changed:()=>false};
if(ids.some(name=>!ui[name]))return legacy;
if(typeof TextEncoder==='undefined'||typeof TextDecoder==='undefined'){
  ui.controls.hidden=true;ui.previous.disabled=true;ui.next.disabled=true;
  ui.position.textContent='浏览器缺少有界读取支持，使用最近 200 条只读视图。';return legacy;
}
const countLabel=$('task-count');if(countLabel)countLabel.hidden=true;
const encoder=new TextEncoder(),decoder=new TextDecoder('utf-8',{fatal:true});
const lifecycleLabels={all:'全部任务',current:'当前任务（记录状态）',history:'历史任务',unknown:'状态未知'};
const lifecycleButtons={};Object.keys(lifecycleLabels).forEach(key=>{lifecycleButtons[key]=$('task-browser-'+key);});
let state={q:'',status:'',order:'newest',limit:50,offset:0,revision:'',lifecycle:'all'},generation=0,available=null,active=true,notice='',draftDirty=false;
function fail(message){throw Error(message||'任务浏览结果与当前窗口契约冲突，旧结果未保留。');}
function object(value){if(!value||typeof value!=='object'||Array.isArray(value))fail();return value;}
function count(value,max=163840){if(!Number.isSafeInteger(value)||value<0||value>max)fail();return value;}
function text(value,maximum){
  if(typeof value!=='string')fail();const bytes=encoder.encode(value);
  if(bytes.length>maximum||decoder.decode(bytes)!==value||/[\u0000-\u001f\u007f-\u009f]/.test(value))fail('查找文字无效或超过 '+maximum+' UTF-8 字节；尚未发送。');return value;
}
function clearSelection(){selected='';selectedGoal='';selectedIntent='';selectedRepair='';selectedResource='';selectedFeedback='';selectedAttention='';}
function current(request){return active&&request.generation===generation&&request.source===source.value&&request.credential===token;}
function capture(chosen){
  const params=new URLSearchParams();params.set('limit',String(state.limit));params.set('offset',String(state.offset));
  params.set('order',state.order);if(chosen)params.set('source',text(chosen,512));
  if(state.q)params.set('q',state.q);if(state.status)params.set('status',state.status);
  if(state.lifecycle!=='all')params.set('lifecycle',state.lifecycle);
  if(state.offset){if(!/^tw-[a-f0-9]{64}$/.test(state.revision))fail('缺少当前窗口版本，请回到首页。');params.set('revision',state.revision);}
  return Object.freeze({...state,source:chosen,generation,credential:token,path:'/api/task-browser?'+params.toString()});
}
function lifecycleNavigation(){
  Object.keys(lifecycleButtons).forEach(key=>{const button=lifecycleButtons[key];if(!button)return;
    button.disabled=!active||!connected||authBlocked;
    if(typeof button.setAttribute==='function')button.setAttribute('aria-pressed',String(state.lifecycle===key));});
}
function navigation(){
  lifecycleNavigation();
  const enabled=active&&connected&&!authBlocked&&!!token&&!!available;
  ui.previous.disabled=!enabled||!available.has_previous;ui.next.disabled=!enabled||!available.has_next;
}
function reading(){
  available=null;ui.empty.hidden=true;ui.position.textContent='正在核对任务窗口…';navigation();
}
function showNotice(){ui.notice.hidden=!notice;ui.notice.textContent=notice;}
function host(kind){
  if(kind==='clear'||kind==='unavailable'){reading();return;}
  if(kind==='scope'){generation++;state={...state,offset:0,revision:''};notice='';reading();showNotice();return;}
  if(kind!=='credential'&&kind!=='denied'&&kind!=='pagehide')return;
  generation++;state={q:'',status:'',order:'newest',limit:50,offset:0,revision:'',lifecycle:'all'};available=null;notice='';draftDirty=false;
  ui.query.value='';ui.status.replaceChildren(new Option('全部状态',''));ui.order.value='newest';ui.limit.value='50';
  ui.caption.textContent='查找任务与排序';ui.applied.textContent='只在已接入的有界记录中查找；不是全量历史或目标验收。';
  if(kind==='pagehide'){active=false;requestVersion++;if(pending)pending.abort();pending=null;busy=false;token='';connected=false;authBlocked=true;stopPolling();clearView('页面已离开，请重新连接。');}
  else if(kind==='credential')active=true;
  reading();showNotice();
}
function admit(view,request){
  if(!current(request))fail('任务查找条件已变化，旧响应不可发布。');object(view);const b=object(view.browse);
  if(view.schema_version!==1||view.window_only!==true||b.window_only!==true||!Array.isArray(view.tasks)||view.tasks.length>200||
    !Array.isArray(view.sources)||view.sources.length>64)fail();
  const sources=new Set(),tasks=new Set();
  view.sources.forEach(row=>{object(row);if(!/^src-[a-f0-9]{24}$/.test(row.source_id)||sources.has(row.source_id)||
    request.source&&row.source_id!==request.source&&row.name!==request.source)fail();sources.add(row.source_id);});
  view.tasks.forEach(row=>{object(row);if(!/^tc-[a-f0-9]{32}$/.test(row.task_id)||tasks.has(row.task_id)||!sources.has(row.source_id))fail();tasks.add(row.task_id);});
  const observed=count(view.observed_task_count),matched=count(b.matched_count),returned=count(b.returned_count,200);
  if(matched>observed||returned!==view.tasks.length||view.omitted_tasks!==observed-returned||
    b.limit!==request.limit||b.offset!==request.offset||b.order!==request.order||
    returned!==Math.min(b.limit,Math.max(0,matched-b.offset))||(b.offset>0&&b.offset>=matched))fail();
  if(typeof b.window_revision!=='string'||!/^tw-[a-f0-9]{64}$/.test(b.window_revision)||
    request.offset&&b.window_revision!==request.revision)fail();
  if(b.has_next!==(b.offset+returned<matched)||b.has_previous!==(b.offset>0)||
    b.next_offset!==(b.has_next?b.offset+b.limit:null)||b.previous_offset!==(b.has_previous?Math.max(0,b.offset-b.limit):null))fail();
  text(b.search,256);text(b.status,80);text(b.request_search,256);text(b.request_status,80);
  if(b.request_search!==request.q||b.request_status!==request.status)fail('服务回传的查找条件与原请求不匹配。');
  if(request.lifecycle!=='all'||b.lifecycle!==undefined){
    if(b.lifecycle!==request.lifecycle)fail('服务回传的生命周期分类与原请求不匹配。');
    const counts=object(b.lifecycle_counts);Object.keys(lifecycleLabels).forEach(key=>count(counts[key]));
    if(counts.all!==observed||counts.current+counts.history+counts.unknown!==counts.all||matched>counts[request.lifecycle])fail('生命周期分类计数无效。');
  }
  if(!Array.isArray(b.statuses)||b.statuses.length>64||typeof b.statuses_truncated!=='boolean')fail();
  const values=new Set();let total=0;
  b.statuses.forEach(row=>{object(row);text(row.value,80);if(!row.value||values.has(row.value)||!count(row.count))fail();values.add(row.value);total+=row.count;});
  if(total>observed||(!b.statuses_truncated&&total!==observed))fail();
}
function publish(view,request){
  if(!current(request))return;const b=view.browse;
  state={...state,revision:b.window_revision};available=b;
  const start=b.returned_count?b.offset+1:0,end=b.offset+b.returned_count;
  ui.position.textContent=lifecycleLabels[state.lifecycle]+' · '+start+'–'+end+' / 匹配 '+b.matched_count+'；窗口观察 '+view.observed_task_count+'，未返回 '+view.omitted_tasks;
  ui.empty.hidden=b.returned_count!==0;
  const draft=ui.status.value,options=[new Option('全部状态','')];
  b.statuses.forEach(row=>options.push(new Option(row.value+'（窗口 '+row.count+'）',row.value)));
  if(draft&&!b.statuses.some(row=>row.value===draft))options.push(new Option(draft+'（当前条件）',draft));
  ui.status.replaceChildren(...options);ui.status.value=draft;
  ui.caption.textContent=state.q||state.status?'查找条件已应用 · 可展开修改':'查找任务与排序';
  ui.applied.textContent=(draftDirty?'草稿尚未应用。当前结果使用查找：':'已应用查找：')+(state.q||'全部')+'；状态：'+(state.status||'全部')+
    '；状态计数来自整个已接入窗口'+(b.statuses_truncated?'（状态列表已截断）':'')+'，不是目标验收。';
  navigation();showNotice();
}
async function json(response){
  if(!(response.headers.get('content-type')||'').toLowerCase().startsWith('application/json'))fail('任务浏览服务未返回 JSON。');
  const reader=response.body&&response.body.getReader();if(!reader)fail('任务浏览响应不可有界读取。');
  const chunks=[];let size=0;
  try{while(true){const chunk=await reader.read();if(chunk.done)break;size+=chunk.value.byteLength;
    if(size>5*1024*1024){await reader.cancel();fail('任务浏览响应超过 5 MiB 读取上限。');}chunks.push(chunk.value);}}
  finally{reader.releaseLock();}
  const bytes=new Uint8Array(size);let offset=0;chunks.forEach(chunk=>{bytes.set(chunk,offset);offset+=chunk.byteLength;});
  return object(JSON.parse(decoder.decode(bytes)));
}
function load(){
  if(!active||!connected||authBlocked||!token){notice='请先连接任务中心，再应用查找条件。';showNotice();return;}
  generation++;available=null;clearSelection();reading();showNotice();void refresh(true);
}
function apply(reset=false){
  try{
    const q=reset?'':text(ui.query.value,256),status=reset?'':text(ui.status.value,80);
    const order=reset?'newest':ui.order.value,limit=Number(reset?50:ui.limit.value);
    if(!['newest','oldest'].includes(order)||![25,50,100,200].includes(limit))fail('查找顺序或每页条数无效。');
    state={...state,q,status,order,limit,offset:0,revision:''};notice='';draftDirty=false;
    if(reset){ui.query.value='';ui.status.value='';ui.order.value='newest';ui.limit.value='50';}
    load();
  }catch(error){notice=error.message;showNotice();}
}
function page(direction){
  if(!available||direction==='next'&&!available.has_next||direction==='previous'&&!available.has_previous)return;
  state={...state,offset:direction==='next'?available.next_offset:available.previous_offset};notice='';load();
}
function changed(error,request){
  if(!request||!current(request)||!request.offset||error.status!==409||error.code!=='window_changed')return false;
  state={...state,offset:0,revision:''};generation++;available=null;clearSelection();
  notice='已接入记录窗口发生变化，已回到首页重新读取；旧页和详情已清除，请重新核对。';showNotice();
  Promise.resolve().then(()=>{if(active&&connected&&!authBlocked&&token)void refresh(true);});return true;
}
function openManaged(){
  const box=$('workspace-control-box'),overview=$('wc-sessions-overview');if(box)box.open=true;if(overview)overview.open=true;
}
function lifecycle(value){
  if(!Object.prototype.hasOwnProperty.call(lifecycleLabels,value)||!active||!connected||authBlocked)return;
  instanceBrowser.host('scope');state={...state,lifecycle:value,offset:0,revision:''};notice='';if(value==='current')openManaged();load();
}
function openSource(id,value='all',name='项目'){
  if(!/^src-[a-f0-9]{24}$/.test(id)||!Object.prototype.hasOwnProperty.call(lifecycleLabels,value)||!active||!connected||authBlocked)return;
  if(!Array.from(source.options||source.children).some(row=>row.value===id))source.appendChild(new Option(name,id));
  state={q:'',status:'',order:'newest',limit:50,offset:0,revision:'',lifecycle:value};
  ui.query.value='';ui.status.value='';ui.order.value='newest';ui.limit.value='50';notice='';draftDirty=false;
  source.value=id;source.dispatchEvent(new Event('change'));
  const panel=$('task-workspace');if(panel&&typeof panel.scrollIntoView==='function')panel.scrollIntoView({block:'start'});
}
Object.keys(lifecycleButtons).forEach(key=>{const button=lifecycleButtons[key];if(button)button.addEventListener('click',()=>lifecycle(key));});
const manage=$('manage-current-project');if(manage)manage.addEventListener('click',openManaged);
ui.form.addEventListener('submit',event=>{event.preventDefault();apply();});
ui.reset.addEventListener('click',()=>apply(true));ui['empty-reset'].addEventListener('click',()=>apply(true));
ui.previous.addEventListener('click',()=>page('previous'));ui.next.addEventListener('click',()=>page('next'));
['query','status','order','limit'].forEach(name=>ui[name].addEventListener('input',()=>{
  draftDirty=true;
  ui.applied.textContent='正在编辑查找草稿，尚未应用；当前页仍使用已应用的条件。';
}));
if(typeof window!=='undefined'&&window.addEventListener)window.addEventListener('pagehide',()=>host('pagehide'));
ui.query.value='';ui.order.value='newest';ui.limit.value='50';navigation();
return {enabled:true,capture,current,admit,publish,host,pending:reading,changed,json,openSource};
})();
"""
