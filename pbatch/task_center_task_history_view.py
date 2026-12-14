"""Independent read-only projection of durably recorded local Web task history."""

TASK_HISTORY_MARKUP = """
<section id="local-task-history" aria-label="服务任务历史（持久保存）">
<h3>服务任务历史（持久保存）</h3>
<p class="note">历史记录独立于下方当前服务内存任务，重启后可读取。只覆盖此工作区启用持久保存后的记录；旧历史未回填，不恢复会话或执行授权。</p>
<p id="local-task-history-scope" class="note"></p>
<div class="local-history-tools">
<label>记录范围 <select id="local-task-history-filter" disabled><option value="all">全部记录</option><option value="history">已记录终态</option><option value="unknown">状态未知</option></select></label>
<label>在本次元数据中查找 <input id="local-task-history-search" maxlength="256" autocomplete="off" placeholder="会话名称、任务、轮次或记录者 ID" disabled></label>
<button id="local-task-history-refresh" type="button" disabled>读取服务任务历史</button>
</div>
<p id="local-task-history-count" class="note">尚未读取持久历史，不把未知显示为零。</p>
<p id="local-task-history-note" role="status">点击读取按钮或上方“本服务任务”入口，只读取历史目录；结果正文仍需逐项点选。</p>
<a id="local-task-history-reconnect" href="#connection-panel" hidden>打开访问令牌表单，显式重新连接</a>
<div id="local-task-history-list"></div>
<section id="local-task-history-observation" hidden aria-label="指定历史任务的已读结果">
<h4 id="local-task-history-title"></h4><p id="local-task-history-meta" class="note"></p>
<h4>指令摘录</h4><pre id="local-task-history-prompt"></pre>
<h4>持久记录的回复片段</h4><pre id="local-task-history-text" tabindex="0"></pre>
<h4>持久记录的原因</h4><pre id="local-task-history-reason"></pre>
<button id="local-task-history-draft" type="button" disabled>引用历史结果起草</button>
<p id="local-task-history-draft-note" class="note" role="status">需先读取有正文的持久终态，并核对当前草稿目标。</p>
<button id="local-task-history-clear" type="button" disabled>清除当前历史结果</button>
</section></section>
"""

TASK_HISTORY_STYLE = """
#local-task-history{border-bottom:1px solid #bbb;padding-bottom:1rem;margin-bottom:1rem;min-width:0;overflow-wrap:anywhere}
#local-task-history-scope,#local-task-history-note,#local-task-history-meta{white-space:pre-wrap}
.local-history-tools{display:flex;flex-wrap:wrap;align-items:end;gap:.4rem 1rem}
.local-history-tools label{display:flex;flex-direction:column;min-width:0;max-width:100%}
#local-task-history-search{font:inherit;padding:.5rem;box-sizing:border-box;max-width:100%;width:22rem}
#local-task-history-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,22rem),1fr));gap:.6rem}
.local-task-history-card{padding:.75rem;border:1px solid #ddd;border-radius:.4rem;min-width:0}
.local-task-history-card h4{font-size:1rem;margin:.2rem 0 .6rem}.local-task-history-card p{white-space:pre-wrap;margin:.4rem 0}
#local-task-history-observation{border-top:1px solid #bbb;margin-top:1rem}#local-task-history-observation pre{max-height:28rem;overflow:auto}
@media(max-width:600px){.local-history-tools{display:block}.local-history-tools label{margin:.5rem 0}#local-task-history-search{width:100%}}
"""

TASK_HISTORY_SCRIPT = r"""
localTaskHistory=(()=>{
'use strict';
const ids=['local-task-history','local-task-history-scope','local-task-history-filter','local-task-history-search',
  'local-task-history-refresh','local-task-history-count','local-task-history-note','local-task-history-reconnect',
  'local-task-history-list','local-task-history-observation','local-task-history-title','local-task-history-meta',
  'local-task-history-prompt','local-task-history-text','local-task-history-reason','local-task-history-clear'];
const [panel,scope,filter,search,refreshButton,countNote,note,reconnect,list,observation,title,meta,prompt,body,reason,clearButton]=ids.map(id=>$(id));
const empty={host:()=>{},sync:()=>{}};if(ids.some(id=>!$(id)))return empty;
if(typeof TextEncoder==='undefined'||typeof TextDecoder==='undefined'||typeof AbortController==='undefined'){
  list.replaceChildren();observation.hidden=true;[scope,title,meta,prompt,body,reason].forEach(item=>{item.textContent='';});
  note.textContent='浏览器缺少有界历史读取能力，历史目录不可用；未读取任何历史正文。';return empty;
}
const encoder=new TextEncoder(),decoder=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true});
const prefix='/api/workspace-history',schema='abr.workspace-task-history.v1';
const sessionPattern=/^mb-[A-Za-z0-9_-]{8,80}$/,jobPattern=/^job-[a-f0-9]{32}$/;
const sourcePattern=/^src-[a-f0-9]{24}$/,contextPattern=/^[a-f0-9]{64}$/,writerPattern=/^wh-[a-f0-9]{32}$/;
const rowFields=['session_id','name','job_id','turn_id','state','recorded_state','created_at','completed_at','recorded_at','writer_id','result_available'];
const terminal=['completed','failed','cancelled'];
const states={queued:'已记录排队',running:'已记录运行中',interrupting:'已记录取消处理中',completed:'已记录完成',failed:'已记录失败',cancelled:'已记录取消终态',unknown:'状态未知'};
const errors={history_unavailable:'持久历史当前不可用或记录无法核对，旧目录和结果已清除；未修复或重放任务。',
  history_not_found:'指定会话和任务没有可读的持久记录，未改读其它任务。',history_context_changed:'历史读取范围已变化，旧目录和结果已清除。',
  history_secret:'历史响应包含当前访问凭据，服务已拒绝返回；此历史投影已清除。',invalid_request:'历史读取请求无效，旧结果已清除。',
  route_not_found:'当前服务没有可用的持久历史接口；不会用当前会话结果冒充历史。'};
let cfg=null,catalog=null,snapshot=null,started=false,locked=false,active=true,ready=false,reading=false,working=false;
let credential='',choice='',query='',range='all',generation=0,reader=null,acceptedAt=0;
let draftBridge={sync:()=>{}};
const cards=new Map(),admitted=new Map();
const clock=()=>typeof performance!=='undefined'&&performance.now?performance.now():Date.now();
function fail(){throw Error('持久历史响应或当前读取范围无法核对，旧数据已清除。');}
function object(input){if(!input||typeof input!=='object'||Array.isArray(input))fail();return input;}
function value(row,key){const item=Object.getOwnPropertyDescriptor(object(row),key);if(!item||!Object.prototype.hasOwnProperty.call(item,'value'))fail();return item.value;}
function keys(row,names){if(Object.keys(object(row)).length!==names.length||names.some(name=>!Object.prototype.hasOwnProperty.call(row,name)))fail();}
function text(input,maximum){
  if(typeof input!=='string'||input.length>maximum)fail();const bytes=encoder.encode(input);
  if(bytes.length>maximum||decoder.decode(bytes)!==input||token&&input.includes(token))fail();return input;
}
function integer(input,maximum){if(!Number.isSafeInteger(input)||input<0||input>maximum)fail();return input;}
function identity(input,pattern){text(input,128);if(!pattern.test(input))fail();return input;}
function timestamp(input){return input===null?null:text(input,64);}
function shown(input){return input===null||input===''?'未追踪':String(input);}
function node(tag,label){const item=document.createElement(tag);if(label!==undefined)item.textContent=label;return item;}
function visible(){return active&&connected&&!authBlocked&&!!token&&document.visibilityState!=='hidden';}
function rowKey(row){return JSON.stringify([row.session_id,row.job_id]);}
function rowStamp(row){return JSON.stringify(rowFields.map(key=>row[key]));}
function scopeStamp(current=cfg){return current?JSON.stringify([credential,choice,current.context,current.source_id,current.workspace]):'';}
function stop(){generation++;if(reader)reader.abort();reader=null;reading=false;working=false;}
function erase(){snapshot=null;observation.hidden=true;[title,meta,prompt,body,reason].forEach(item=>{item.textContent='';});}
function discardCatalog(reset=false){
  cfg=null;catalog=null;ready=false;acceptedAt=0;cards.clear();admitted.clear();list.replaceChildren();scope.textContent='';erase();
  countNote.textContent='尚未读取持久历史，不把未知显示为零。';
  if(reset){query='';range='all';search.value='';filter.value='all';}
}
function clear(message,reset=false){
  stop();discardCatalog(reset);note.textContent=message||'持久历史当前不可用。';controls();
}
function context(row){
  keys(row,['schema','enabled','context','source_id','workspace','grants_execution']);
  if(value(row,'schema')!=='abr.workspace-history-context.v1'||value(row,'enabled')!==true||value(row,'grants_execution')!==false)fail();
  return {context:identity(value(row,'context'),contextPattern),source_id:identity(value(row,'source_id'),sourcePattern),workspace:text(value(row,'workspace'),4096)};
}
function sameContext(a,b){return !!a&&!!b&&a.context===b.context&&a.source_id===b.source_id&&a.workspace===b.workspace;}
function envelope(row,current){
  if(value(row,'schema')!==schema||value(row,'context')!==current.context||value(row,'source_id')!==current.source_id||
    value(row,'window_only')!==true||value(row,'persistent')!==true||value(row,'grants_execution')!==false)fail();
}
function task(row){
  keys(row,rowFields);const item={session_id:identity(value(row,'session_id'),sessionPattern),name:text(value(row,'name'),128),job_id:identity(value(row,'job_id'),jobPattern),
    turn_id:text(value(row,'turn_id'),128),state:text(value(row,'state'),128),recorded_state:text(value(row,'recorded_state'),128),created_at:text(value(row,'created_at'),64),
    completed_at:timestamp(value(row,'completed_at')),recorded_at:text(value(row,'recorded_at'),64),writer_id:identity(value(row,'writer_id'),writerPattern),result_available:value(row,'result_available')};
  if(!Object.prototype.hasOwnProperty.call(states,item.recorded_state)||typeof item.result_available!=='boolean'||
    item.state!==(terminal.includes(item.recorded_state)?item.recorded_state:'unknown')||item.result_available!==terminal.includes(item.recorded_state)||
    (item.completed_at!==null)!==terminal.includes(item.recorded_state))fail();return item;
}
function metadata(row,current){
  keys(row,['schema','context','source_id','window_only','persistent','grants_execution','coverage','tasks','returned_count']);envelope(row,current);
  const coverage=value(row,'coverage');keys(coverage,['max_tasks','records','complete_inventory','preexisting_history']);
  if(value(coverage,'max_tasks')!==512||value(coverage,'complete_inventory')!==false||value(coverage,'preexisting_history')!=='not_backfilled')fail();
  const rows=value(row,'tasks'),count=integer(value(row,'returned_count'),512);
  if(!Array.isArray(rows)||rows.length!==count||integer(value(coverage,'records'),512)!==count)fail();
  const result=rows.map(task),seen=new Set();result.forEach(item=>{const key=rowKey(item);if(seen.has(key))fail();seen.add(key);});return {coverage,tasks:result};
}
function observed(row,current,card){
  keys(row,['schema','context','source_id','window_only','persistent','grants_execution','task','prompt_excerpt','prompt_is_excerpt','text','text_truncated','text_is_excerpt','reason','observed_at','reply_byte_limit']);
  envelope(row,current);const item=task(value(row,'task'));
  if(rowKey(item)!==card.key||rowStamp(item)!==card.stamp||value(row,'prompt_is_excerpt')!==true||value(row,'text_is_excerpt')!==true||
    value(row,'reply_byte_limit')!==16384||typeof value(row,'text_truncated')!=='boolean')fail();
  return {task:item,prompt:text(value(row,'prompt_excerpt'),1024),text:text(value(row,'text'),16384),reason:text(value(row,'reason'),1024),at:text(value(row,'observed_at'),64),truncated:value(row,'text_truncated')};
}
async function json(response){
  if(!(response.headers.get('content-type')||'').toLowerCase().startsWith('application/json'))fail();
  const stream=response.body&&response.body.getReader();if(!stream)fail();const chunks=[];let size=0;
  try{while(true){const item=await stream.read();if(item.done)break;size+=item.value.byteLength;if(size>1048576){await stream.cancel();fail();}chunks.push(item.value);}}
  finally{stream.releaseLock();}
  const bytes=new Uint8Array(size);let offset=0;chunks.forEach(chunk=>{bytes.set(chunk,offset);offset+=chunk.byteLength;});
  try{return object(JSON.parse(decoder.decode(bytes)));}catch(error){throw Error('历史响应不是有效的有界 JSON，旧数据已清除。');}
}
async function request(path,current,controller){
  const headers={Authorization:'Bearer '+credential};if(current)headers['X-ABR-Workspace-Context']=current.context;
  const response=await fetch(prefix+path,{headers,signal:controller.signal,credentials:'omit',redirect:'error',mode:'same-origin',cache:'no-store'});
  if(response.status===401){const error=Error('服务任务历史认证失效。');error.historyAuth=true;throw error;}
  const row=await json(response);
  if(!response.ok){keys(row,['error']);const detail=value(row,'error');keys(detail,['code','message']);const code=text(value(detail,'code'),128);text(value(detail,'message'),2048);
    const error=Error(errors[code]||'持久历史读取失败（HTTP '+response.status+'），旧数据已清除。');error.historyAuth=response.status===403&&code==='authorization_required';throw error;}
  if(response.status!==200)fail();keys(row,['data']);return value(row,'data');
}
function still(version,captured,chosen){return version===generation&&visible()&&!locked&&credential===captured&&token===captured&&choice===chosen&&source.value===chosen;}
function usable(){return visible()&&!locked&&ready&&!!cfg&&!!catalog&&credential===token&&choice===source.value&&(!choice||choice===cfg.source_id)&&clock()-acceptedAt<15000;}
function validCard(card){return usable()&&!reading&&!working&&cards.get(card.key)===card&&admitted.get(card.key)===card.row&&card.scope===scopeStamp()&&
  Array.from(list.children).includes(card.element)&&Array.from(card.element.children).includes(card.button);}
function controls(){
  refreshButton.disabled=!visible()||locked||reading||working;filter.disabled=!usable()||reading||working;search.disabled=filter.disabled;clearButton.disabled=locked||!snapshot;
  reconnect.hidden=!locked;cards.forEach(card=>{card.button.disabled=!validCard(card);});
  if(locked)note.textContent='服务任务历史认证失效，此投影已停止读取。请通过访问令牌表单显式重新连接核对；当前会话、草稿和未决请求未被历史读取更改。';
  draftBridge.sync();
}
function draftReference(){
  const captured=snapshot,origin=cfg;
  if(!captured||!origin||!captured.value.task.result_available||!terminal.includes(captured.value.task.recorded_state)||!captured.value.text.trim())return null;
  const result=captured.value,row=result.task,reference=Object.freeze({kind:'abr.history-reply-reference.v1',source_id:origin.source_id,writer_id:row.writer_id,
    session_id:row.session_id,job_id:row.job_id,turn_id:row.turn_id,recorded_status:row.recorded_state,recorded_at:row.recorded_at,observed_at:result.at,text:result.text,text_truncated:result.truncated});
  const isCurrent=()=>snapshot===captured&&sameContext(cfg,origin)&&visible()&&!locked&&scopeStamp()===captured.scope&&
    !!admitted.get(captured.key)&&rowStamp(admitted.get(captured.key))===captured.stamp;
  return Object.freeze({reference,workspace:origin.workspace,history_context:origin.context,isCurrent,isReady:()=>isCurrent()&&usable()&&!reading&&!working});
}
function matches(row){if(range==='history'&&!terminal.includes(row.state)||range==='unknown'&&row.state!=='unknown')return false;
  return !query||[row.name,row.session_id,row.job_id,row.turn_id,row.state,row.recorded_state,row.writer_id].join('\n').toLocaleLowerCase().includes(query.toLocaleLowerCase());}
function createCard(row){
  const element=node('article'),heading=node('h4'),fields=node('p'),status=node('p'),timing=node('p'),button=node('button','查看历史结果');
  element.className='local-task-history-card';button.className='local-task-history-result';button.type='button';element.append(heading,fields,status,timing,button);
  const card={key:rowKey(row),row,element,heading,fields,status,timing,button,stamp:rowStamp(row),scope:scopeStamp()};button.addEventListener('click',()=>void readResult(card));return card;
}
function renderRows(){
  if(!catalog)return;const retained=new Set(catalog.tasks.map(rowKey));for(const [key,card] of cards){if(!retained.has(key)){card.element.remove();cards.delete(key);}}
  catalog.tasks.forEach(row=>{
    const key=rowKey(row);let card=cards.get(key);if(!card){card=createCard(row);cards.set(key,card);}Object.assign(card,{row,stamp:rowStamp(row),scope:scopeStamp()});
    card.element.dataset.sessionId=row.session_id;card.element.dataset.jobId=row.job_id;card.heading.textContent=row.name||row.session_id;
    card.fields.textContent='任务：'+row.job_id+'\n会话：'+row.session_id+'\n轮次：'+shown(row.turn_id)+'\n历史记录者：'+row.writer_id+'（不是当前会话所有权）';
    card.status.textContent='持久记录状态：'+states[row.state]+'；原记录：'+states[row.recorded_state]+
      (row.result_available?'。已有持久终态片段；不表示目标验收。':'。未观测到持久终态；不能推断任务已停止、失败或成功。');
    card.timing.textContent='创建：'+shown(row.created_at)+'\n结束：'+shown(row.completed_at)+'\n记录：'+shown(row.recorded_at);
  });
  const shownRows=catalog.tasks.filter(matches),elements=shownRows.map(row=>cards.get(rowKey(row)).element),wanted=new Set(elements),focus=document.activeElement;
  Array.from(list.children).forEach(element=>{if(!wanted.has(element))element.remove();});elements.forEach((element,index)=>{if(list.children[index]!==element)list.insertBefore(element,list.children[index]||null);});
  if(focus&&focus.isConnected&&wanted.has(focus.parentElement)&&document.activeElement!==focus&&typeof focus.focus==='function')focus.focus({preventScroll:true});
  countNote.textContent='本次读取 '+catalog.coverage.records+' / 512 条持久记录；筛选显示 '+shownRows.length+' 条。目录不是完整历史；旧历史未回填。';controls();
}
async function refresh(explicit=false){
  if(explicit)started=true;if(!started||!visible()||locked)return false;
  if(!explicit&&(working||reading)&&still(generation,credential,choice))return false;stop();credential=token;choice=source.value;ready=false;reading=true;controls();
  const version=generation,captured=credential,chosen=choice,controller=new AbortController();reader=controller;const timer=setTimeout(()=>controller.abort(),15000);
  note.textContent='正在核对持久历史目录；只读取元数据，不预取指令、回复或原因。';
  try{
    const incoming=context(await request('/context',null,controller));if(!still(version,captured,chosen))return false;
    if(chosen&&chosen!==incoming.source_id){clear('当前筛选是其它项目；历史目录已清除。请切回此固定工作区或所有已接入项目后再读取。',true);return false;}
    if(cfg&&!sameContext(cfg,incoming)){discardCatalog(true);controls();}
    const next=metadata(await request('/tasks',incoming,controller),incoming);const closing=context(await request('/context',null,controller));
    if(!still(version,captured,chosen))return false;if(!sameContext(incoming,closing))fail();cfg=closing;catalog=next;admitted.clear();next.tasks.forEach(row=>admitted.set(rowKey(row),row));
    if(snapshot&&(!admitted.has(snapshot.key)||snapshot.stamp!==rowStamp(admitted.get(snapshot.key))||snapshot.scope!==scopeStamp()))erase();
    ready=true;acceptedAt=clock();scope.textContent='固定工作区：'+cfg.workspace+'\n来源：'+cfg.source_id+'\n历史服务上下文：'+cfg.context+
      '\n持久目录最多 512 条；不是完整历史，既有旧记录未回填。历史记录者标识不授予会话控制权。';renderRows();
    refreshButton.textContent='刷新持久历史';note.textContent=snapshot?'目录已重新核对；保留上次显式读取的同记录快照，未自动更新正文。':'目录已核对；点击具体任务才读取其持久结果摘录。历史不会恢复会话或重放指令。';return true;
  }catch(error){if(!still(version,captured,chosen))return false;if(error.historyAuth)locked=true;clear(error.message||'持久历史当前不可用，旧数据已清除。');return false;}
  finally{clearTimeout(timer);if(version===generation){reader=null;reading=false;controls();}}
}
function showResult(result,card){
  snapshot={key:card.key,stamp:card.stamp,scope:scopeStamp(),value:result};title.textContent='指定历史任务：'+result.task.job_id;
  meta.textContent='会话 '+result.task.session_id+'\n历史记录者 '+result.task.writer_id+'\n观察于 '+result.at+
    '\n这是显式读取的持久记录快照，未自动更新。指令、回复和原因均为摘录，不是完整 provider 历史或目标验收。'+
    (result.task.result_available?'\n已有持久记录的终态片段；不会恢复或重放执行。':'\n没有持久观测到的终态，以下不构成成功结果，也不证明原执行者已停止。')+
    (result.truncated?'\n回复片段已按字节上限裁剪。':'\n本次没有再次裁剪，不能据此证明原回复完整。');
  prompt.textContent=result.prompt||'（未记录指令摘录）';body.textContent=result.text||'（本次未记录回复正文）';reason.textContent=result.reason||'（未记录原因）';
  observation.hidden=false;note.textContent='已读取指定会话、指定任务的持久记录片段；没有发送、下载或执行。';
  if(typeof body.focus==='function')body.focus({preventScroll:true});if(typeof observation.scrollIntoView==='function')observation.scrollIntoView({block:'start'});
}
async function readResult(card){
  if(!validCard(card))return;const current=cfg,stamp=card.stamp,key=card.key,scopeAt=scopeStamp();stop();erase();working=true;controls();
  const version=generation,captured=credential,chosen=choice,controller=new AbortController();reader=controller;const timer=setTimeout(()=>controller.abort(),15000);
  note.textContent='正在显式读取指定历史记录，不改读当前或最新任务。';
  try{
    const result=await request('/sessions/'+encodeURIComponent(card.row.session_id)+'/tasks/'+encodeURIComponent(card.row.job_id),current,controller);
    if(!still(version,captured,chosen))return;const closing=context(await request('/context',null,controller));if(!still(version,captured,chosen))return;
    if(!sameContext(current,closing)||cfg!==current||scopeAt!==scopeStamp()||cards.get(key)!==card||card.stamp!==stamp||admitted.get(key)!==card.row)fail();
    showResult(observed(result,current,card),card);
  }catch(error){if(!still(version,captured,chosen))return;if(error.historyAuth)locked=true;clear(error.message||'指定历史记录不可用，旧数据已清除。');}
  finally{clearTimeout(timer);if(version===generation){reader=null;working=false;controls();}}
}
function changeFilter(){
  try{const next=text(search.value,256);if(!['all','history','unknown'].includes(filter.value))fail();stop();erase();query=next;range=filter.value;renderRows();note.textContent='只筛选本次已读元数据，未读取结果正文。';}
  catch(error){note.textContent='查找文本需为 256 UTF-8 字节内的有效文本；未应用新条件。';}controls();
}
function host(kind){
  if(kind==='credential'){active=true;locked=false;clear('连接凭据变化，旧历史已清除，请重新核对。',true);}
  else if(kind==='clear'){if((working||reading)&&still(generation,credential,choice))return;stop();ready=false;note.textContent=snapshot?'账本正在刷新；保留上次显式读取的历史快照，未自动更新正文。':'账本正在刷新；未决历史读取已取消。';controls();}
  else if(kind==='tasks'){if(started&&!locked)void refresh();}
  else if(['scope','denied','unavailable','pagehide'].includes(kind)){if(kind==='pagehide')active=false;clear('页面、来源或连接变化，旧历史目录和结果已清除。',true);}
}
refreshButton.addEventListener('click',()=>void refresh(true));filter.addEventListener('change',changeFilter);search.addEventListener('input',changeFilter);
clearButton.addEventListener('click',()=>{stop();erase();note.textContent='当前历史结果已清除，重新读取需再次点选。';controls();});
const navigation=$('owned-tasks-open');if(navigation)navigation.addEventListener('click',()=>void refresh(true));
reconnect.addEventListener('click',event=>{if(event&&event.preventDefault)event.preventDefault();if(!locked)return;
  showTokenForm(true);const input=$('token-input');if(input&&typeof input.focus==='function')input.focus({preventScroll:true});const form=$('token-form');if(form&&typeof form.scrollIntoView==='function')form.scrollIntoView({block:'center'});});
if(document.addEventListener)document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='hidden')clear('页面已隐藏，私有历史目录和结果已清除。',true);});
if(typeof window!=='undefined'&&window.addEventListener)window.addEventListener('pagehide',()=>host('pagehide'));
const draftButton=$('local-task-history-draft'),draftNote=$('local-task-history-draft-note');
if(draftButton&&draftNote&&typeof workspaceControl.historyDraftBridge==='function')draftBridge=workspaceControl.historyDraftBridge(draftButton,draftNote,draftReference);
else if(draftNote)draftNote.textContent='当前入口缺少安全草稿交接能力；历史仍可读取。请显式启用 abr web --control，并使用本机回环或 HTTPS 安全上下文。';
clear('点击读取按钮或上方“本服务任务”入口，只读取历史目录；结果正文仍需逐项点选。',true);return {host,sync:controls};
})();
"""
