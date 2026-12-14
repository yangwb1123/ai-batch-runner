"""Explicit current-file previews for an already selected, admitted task."""

OUTPUTS_MARKUP = """
<section id="task-outputs" hidden aria-label="任务结果文件">
<h3>任务结果文件</h3>
<p class="note">以下是当前任务声明的结果。先读取产物列表，再点选文本预览；不会自动发送、下载或执行文件。</p>
<ul id="task-output-declarations"></ul>
<button id="task-output-load" type="button" disabled>读取本任务产物列表</button>
<p id="task-output-status" role="status">选择任务后可读取其声明的结果文件。</p>
<div id="task-output-list"></div>
<section id="task-output-preview" hidden aria-label="已读结果文件快照">
<h4 id="task-output-preview-name"></h4><p id="task-output-preview-meta" class="note"></p>
<pre id="task-output-content" tabindex="0"></pre>
<button id="task-output-clear" type="button">清除当前预览</button>
</section>
</section>
"""

OUTPUTS_STYLE = """
#task-outputs{margin:1rem 0;padding:1rem;border:1px solid #bbb;border-radius:.5rem;overflow-wrap:anywhere;min-width:0}
#task-output-declarations{padding-left:1.3rem}#task-output-list article{padding:.5rem 0;border-top:1px solid #ddd}
#task-output-list p{margin:.3rem 0}#task-output-preview pre{max-height:30rem;overflow:auto;tab-size:4}
#task-output-preview-meta{white-space:pre-wrap}#task-output-status{white-space:pre-wrap}
"""

OUTPUTS_SCRIPT = r"""
taskOutputs=(()=>{
'use strict';
const ids=['task-outputs','task-output-load','task-output-declarations','task-output-status','task-output-list',
  'task-output-preview','task-output-preview-name','task-output-preview-meta','task-output-content','task-output-clear'];
const [panel,loadButton,declarations,status,list,preview,name,meta,content,clearButton]=ids.map(id=>$(id));
const empty={select:()=>{},host:()=>{},sync:()=>{}};
if(ids.some(id=>!$(id)))return empty;
if(typeof TextEncoder==='undefined'||typeof TextDecoder==='undefined'||typeof AbortController==='undefined'||
  typeof setTimeout!=='function'||typeof clearTimeout!=='function')return empty;
const encoder=new TextEncoder(),decoder=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true});
const schema='abr.task-outputs.v1',sourcePattern=/^src-[a-f0-9]{24}$/,taskPattern=/^tc-[a-f0-9]{32}$/;
const refPattern=/^out-[a-f0-9]{32}$/,revisionPattern=/^om-[a-f0-9]{64}$/,digestPattern=/^[a-f0-9]{64}$/;
const availability={available:'可预览',missing:'文件不存在',outside_registered_roots:'超出已登记读取范围',unsafe_path:'路径不安全',
  private_path:'私有文件，拒绝预览',not_regular_file:'不是可读取的普通文件',too_large:'超过 64 KiB 预览上限',
  unresolved:'缺少可定位的工作区',invalid_declaration:'产物声明无效',unavailable:'文件当前不可用'};
const errors={output_changed:'声明、来源或文件已经变化，请显式重新读取产物列表。',private_path:'私有文件，未读取正文。',
  unsafe_path:'文件路径不安全，未返回正文。',secret_detected:'文件包含已识别的秘密，未返回正文。',missing:'结果文件不存在，未返回正文。',
  task_not_found:'任务不在当前已接入窗口中，未返回正文。',output_not_found:'产物不在本任务当前声明中。',
  too_large:'文件超过 64 KiB 上限，未截断为完整结果。',binary:'文件不是可显示的 UTF-8 文本，未返回正文。',
  output_capacity:'结果读取正在处理其它请求，请稍后显式重读。',read_timeout:'本次文件读取超时，未返回正文。',
  output_unavailable:'结果文件当前不可用，未返回正文。',invalid_query:'结果读取请求无效。'};
let bound=null,manifest=null,snapshot=null,sources=null,admitted=null,pageCredential='',pageChoice='',pageVersion=-1;
let generation=0,reader=null,reading=false,windowReady=false,active=true;
const cards=new Set();
function fail(){throw Error('结果文件响应或当前任务窗口无法核对，旧预览已清除。');}
function object(row){if(!row||typeof row!=='object'||Array.isArray(row))fail();return row;}
function value(row,key){
  object(row);const item=Object.getOwnPropertyDescriptor(row,key);
  if(!item||!Object.prototype.hasOwnProperty.call(item,'value'))fail();return item.value;
}
function keys(row,names){object(row);if(Object.keys(row).length!==names.length||names.some(key=>!Object.prototype.hasOwnProperty.call(row,key)))fail();}
function text(input,maximum=16384){
  if(typeof input!=='string'||input.length>maximum)fail();const bytes=encoder.encode(input);
  if(bytes.length>maximum||decoder.decode(bytes)!==input||token&&input.includes(token))fail();return input;
}
function count(input,maximum=Number.MAX_SAFE_INTEGER){if(!Number.isSafeInteger(input)||input<0||input>maximum)fail();return input;}
function identity(input,pattern){if(typeof input!=='string'||!pattern.test(input))fail();return input;}
function shown(input){return input===null?'未追踪':String(input);}
function node(tag,label){const item=document.createElement(tag);if(label!==undefined)item.textContent=label;return item;}
function readable(){return active&&connected&&!authBlocked&&!!token&&document.visibilityState==='visible';}
function cryptoReady(){return typeof crypto!=='undefined'&&crypto.subtle&&typeof crypto.subtle.digest==='function';}
function target(){return bound?{task:bound.task,source:bound.source,stamp:bound.stamp,credential:bound.credential,choice:bound.choice}:null;}
function same(captured){return !!captured&&!!bound&&Object.keys(captured).every(key=>captured[key]===target()[key]);}
function current(captured,version){return readable()&&windowReady&&same(captured)&&version===generation&&selected===bound.task&&source.value===bound.choice&&token===bound.credential;}
function erasePreview(){snapshot=null;preview.hidden=true;name.textContent='';meta.textContent='';content.textContent='';}
function abort(){generation++;if(reader)reader.abort();reader=null;reading=false;}
function controls(){
  const usable=readable()&&windowReady&&!!bound&&selected===bound.task&&source.value===bound.choice&&token===bound.credential&&!busy&&!reading;
  loadButton.disabled=!usable;cards.forEach(card=>{card.button.disabled=!usable||!card.row.previewable||!cryptoReady();});
}
function clear(){
  abort();bound=null;manifest=null;snapshot=null;windowReady=false;cards.clear();declarations.replaceChildren();list.replaceChildren();erasePreview();
  panel.hidden=true;status.textContent='选择任务后可读取其声明的结果文件。';controls();
}
function artifact(row){
  keys(row,['path','availability','bytes','validation']);const bytes=value(row,'bytes');
  return {path:text(value(row,'path'),8192),availability:text(value(row,'availability'),128),
    bytes:bytes===null?null:count(bytes),validation:text(value(row,'validation'),128)};
}
function sourceContext(row){
  return ['source_id','name','workspace','data_dir','campaign_state','events_file'].map(key=>text(value(row,key),16384));
}
function discardPage(){sources=null;admitted=null;pageCredential='';pageChoice='';pageVersion=-1;}
function selection(row){
  const task=identity(value(row,'task_id'),taskPattern),origin=identity(value(row,'source_id'),sourcePattern);
  if(!admitted||admitted.get(task)!==row||pageCredential!==token||pageChoice!==source.value||pageVersion!==requestVersion)fail();
  const files=value(row,'artifacts'),delivery=object(value(row,'delivery')),tracked=value(delivery,'declared_files');
  if(!Array.isArray(files)||files.length>16||tracked!==null&&count(tracked,16)!==files.length||!sources||!sources.has(origin))fail();
  const artifacts=files.map(artifact),context=sources.get(origin);
  return {task,source:origin,choice:source.value,credential:token,stamp:JSON.stringify([context,tracked,artifacts]),artifacts,tracked};
}
function select(row){
  if(row===null||row===undefined||!selected){clear();return;}
  try{
    const next=selection(row);if(next.task!==selected||next.choice&&next.choice!==next.source)fail();windowReady=true;
    if(bound&&same({task:next.task,source:next.source,stamp:next.stamp,credential:next.credential,choice:next.choice})){controls();return;}
    abort();manifest=null;cards.clear();list.replaceChildren();erasePreview();bound=next;panel.hidden=false;
    declarations.replaceChildren(...next.artifacts.map(file=>node('li',file.path+' · '+file.availability+' · '+shown(file.bytes)+' 字节')));
    if(!next.artifacts.length)declarations.appendChild(node('li',next.tracked===null?'产物声明未追踪；不把未知当作没有结果。':'本次任务投影没有声明结果文件。'));
    status.textContent='尚未读取产物列表或正文。列表仅显示本次已读任务的声明；不是任务已验收。';controls();
  }catch(error){clear();panel.hidden=false;status.textContent='本任务产物声明当前无法核对，预览不可用。';}
}
function host(kind,payload){
  if(kind==='clear'){
    abort();windowReady=false;if(!bound||!selected||selected!==bound.task||token!==bound.credential||source.value!==bound.choice){clear();return;}
    status.textContent=snapshot?'任务窗口正在刷新；保留的是上次显式读取的快照，未自动刷新文件。':'任务窗口正在刷新；未决文件读取已取消，请核对后显式读取。';controls();return;
  }
  if(kind==='tasks'){
    try{
      if(!Array.isArray(payload.sources)||payload.sources.length>64||!Array.isArray(payload.tasks)||payload.tasks.length>200)fail();
      const incoming=new Map();payload.sources.forEach(row=>{const context=sourceContext(row),id=identity(context[0],sourcePattern);if(incoming.has(id))fail();incoming.set(id,context);});
      const tasks=new Map();payload.tasks.forEach(item=>{const row=value(item,'task'),id=identity(value(row,'task_id'),taskPattern);if(tasks.has(id)||!incoming.has(identity(value(row,'source_id'),sourcePattern)))fail();tasks.set(id,row);});
      sources=incoming;admitted=tasks;pageCredential=token;pageChoice=source.value;pageVersion=requestVersion;windowReady=true;
      if(bound){const chosen=payload.tasks.find(item=>value(value(item,'task'),'task_id')===selected);select(chosen?value(chosen,'task'):null);if(snapshot)status.textContent='任务窗口已重新核对；保留的是上次显式读取的快照，文件未自动刷新。';}
    }catch(error){discardPage();clear();}controls();return;
  }
  if(['scope','credential','denied','unavailable','pagehide'].includes(kind)){
    clear();discardPage();if(kind==='pagehide')active=false;if(kind==='credential')active=true;
  }
}
function catalog(row,captured){
  keys(row,['schema','source_id','task_id','revision','window_only','output_tracking','returned_count','omitted_count','outputs','limits','grants_execution']);
  if(value(row,'schema')!==schema||value(row,'source_id')!==captured.source||value(row,'task_id')!==captured.task||
    value(row,'window_only')!==true||value(row,'grants_execution')!==false||typeof value(row,'output_tracking')!=='boolean')fail();
  const revision=identity(value(row,'revision'),revisionPattern),outputs=value(row,'outputs'),limits=value(row,'limits');
  keys(limits,['files','file_bytes','timeout_seconds','wire_bytes']);
  if(value(limits,'files')!==16||value(limits,'file_bytes')!==65536||value(limits,'timeout_seconds')!==5||value(limits,'wire_bytes')!==524288)fail();
  if(!Array.isArray(outputs)||outputs.length>16||count(value(row,'returned_count'),16)!==outputs.length)fail();count(value(row,'omitted_count'));
  const seen=new Set();const files=outputs.map(file=>{
    keys(file,['ref','path','availability','bytes','previewable','validation']);
    const ref=identity(value(file,'ref'),refPattern),state=text(value(file,'availability'),128),bytes=value(file,'bytes'),allowed=value(file,'previewable');
    if(seen.has(ref)||!Object.prototype.hasOwnProperty.call(availability,state)||typeof allowed!=='boolean'||value(file,'validation')!=='not_reverified')fail();seen.add(ref);
    if(bytes!==null)count(bytes);if(allowed&&(state!=='available'||bytes===null||bytes>65536))fail();
    return {ref,path:text(value(file,'path'),8192),availability:state,bytes,previewable:allowed};
  });return {revision,files,tracking:value(row,'output_tracking'),omitted:value(row,'omitted_count')};
}
async function json(response){
  if(!(response.headers.get('content-type')||'').toLowerCase().startsWith('application/json'))fail();
  const stream=response.body&&response.body.getReader();if(!stream)fail();const chunks=[];let size=0;
  try{while(true){const chunk=await stream.read();if(chunk.done)break;size+=chunk.value.byteLength;
    if(size>524288){await stream.cancel();fail();}chunks.push(chunk.value);}}
  finally{stream.releaseLock();}
  const raw=new Uint8Array(size);let offset=0;chunks.forEach(chunk=>{raw.set(chunk,offset);offset+=chunk.byteLength;});
  return object(JSON.parse(decoder.decode(raw)));
}
function deny(){
  clear();discardPage();token='';connected=false;authBlocked=true;stopPolling();requestVersion++;
  if(pending)pending.abort();pending=null;busy=false;clearView('认证失败，旧任务和结果预览已清除。');noteDenied('结果读取认证失效');
}
async function fetchJSON(path,captured,controller){
  const response=await fetch(path,{headers:{Authorization:'Bearer '+captured.credential},cache:'no-store',signal:controller.signal});
  if(response.status===401){const error=Error('结果读取认证失效');error.auth=true;throw error;}
  const result=await json(response);
  if(!response.ok){
    keys(result,['error','code']);text(value(result,'error'));const code=text(value(result,'code'),128);
    const error=Error(errors[code]||('结果读取失败（HTTP '+response.status+'）'));error.auth=response.status===401||response.status===403&&code==='authorization_required';throw error;
  }return result;
}
function renderCatalog(captured){
  cards.clear();list.replaceChildren();
  manifest.files.forEach(row=>{
    const article=node('article');article.appendChild(node('h4',row.path||'路径未追踪'));
    article.appendChild(node('p',availability[row.availability]+' · '+shown(row.bytes)+' 字节 · 未重新验收'));
    const button=node('button','预览此结果文件');button.type='button';button.className='task-output-open';article.appendChild(button);
    const card={row,button,article,captured,revision:manifest.revision};cards.add(card);
    button.addEventListener('click',()=>readPreview(card));list.appendChild(article);
  });
  status.textContent='已读取 '+manifest.files.length+' 项产物声明；未返回 '+manifest.omitted+' 项。'+
    (manifest.files.length?'正文仍需点选预览。':manifest.tracking?'当前声明窗口没有结果文件。':'任务没有可追踪的产物声明。')+
    (!cryptoReady()?' 当前浏览器缺少安全摘要能力，正文预览不可用。':'');controls();
}
async function operation(work){
  if(!readable()||!windowReady||!bound||busy||reading)return;
  const captured=target();abort();const version=generation,controller=new AbortController();reader=controller;reading=true;controls();
  const timer=setTimeout(()=>controller.abort(),10000);
  try{await work(captured,controller,version);}
  catch(error){
    if(!current(captured,version))return;
    erasePreview();manifest=null;cards.clear();list.replaceChildren();
    if(error.auth){deny();return;}status.textContent=controller.signal.aborted?'结果读取已超时或取消，旧预览已清除。':error.message;
  }finally{clearTimeout(timer);controller.abort();if(reader===controller){reader=null;reading=false;controls();}}
}
async function load(){
  await operation(async(captured,controller,version)=>{
    erasePreview();manifest=null;cards.clear();list.replaceChildren();status.textContent='正在读取本任务产物声明，尚未读取正文…';
    const incoming=await fetchJSON('/api/task-outputs/'+captured.task+'?source='+captured.source,captured,controller);
    if(!current(captured,version))return;manifest=catalog(incoming,captured);renderCatalog(captured);
  });
}
async function fileSnapshot(row,captured,card){
  keys(row,['schema','source_id','task_id','ref','revision','path','observed_at','text','sha256','bytes','content_kind','truncated','validation','grants_execution']);
  if(value(row,'schema')!==schema||value(row,'source_id')!==captured.source||value(row,'task_id')!==captured.task||
    value(row,'ref')!==card.row.ref||value(row,'revision')!==card.revision||value(row,'path')!==card.row.path||
    value(row,'content_kind')!=='text'||value(row,'truncated')!==false||value(row,'validation')!=='not_reverified'||value(row,'grants_execution')!==false)fail();
  const body=text(value(row,'text'),65536),bytes=count(value(row,'bytes'),65536),sha=identity(value(row,'sha256'),digestPattern),at=text(value(row,'observed_at'),128);
  const raw=encoder.encode(body);if(raw.length!==bytes||!Number.isFinite(Date.parse(at))||!cryptoReady())fail();
  const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',raw))).map(byte=>byte.toString(16).padStart(2,'0')).join('');
  if(hash!==sha||bytes!==card.row.bytes)fail();return {text:body,bytes,sha,at,path:card.row.path};
}
async function readPreview(card){
  if(!cards.has(card)||!same(card.captured)||!manifest||card.revision!==manifest.revision||!card.row.previewable||
    !cryptoReady()||!Array.from(list.children).includes(card.article)||!Array.from(card.article.children).includes(card.button))return;
  await operation(async(captured,controller,version)=>{
    erasePreview();status.textContent='正在读取点选文件；最多 64 KiB UTF-8 文本…';
    const path='/api/task-outputs/'+captured.task+'/'+card.row.ref+'?source='+captured.source+'&revision='+card.revision;
    const row=await fetchJSON(path,captured,controller);if(!current(captured,version))return;
    const incoming=await fileSnapshot(row,captured,card);if(!current(captured,version)||!cards.has(card))return;
    snapshot=incoming;name.textContent=incoming.path;content.textContent=incoming.text;
    meta.textContent='读取于 '+incoming.at+' · '+incoming.bytes+' 字节'+(incoming.bytes===0?'（文件为空）':'')+'\nSHA-256 '+incoming.sha+
      '\n这是当前文件的已读快照，未自动刷新；不是历史文件快照或重新验收通过。';
    preview.hidden=false;status.textContent='已读取点选结果文件；未发送、下载或执行。';
    if(typeof content.focus==='function')content.focus({preventScroll:true});
    if(typeof preview.scrollIntoView==='function')preview.scrollIntoView({block:'start'});
  });
}
loadButton.addEventListener('click',()=>void load());clearButton.addEventListener('click',()=>{abort();erasePreview();status.textContent='当前已读快照已清除；重新预览需再次点选。';controls();});
if(document.addEventListener)document.addEventListener('visibilitychange',()=>{if(document.visibilityState!=='visible'){clear();discardPage();}});
if(typeof window!=='undefined'&&window.addEventListener)window.addEventListener('pagehide',()=>host('pagehide',{}));
clear();return {select,host,sync:controls};
})();
"""
