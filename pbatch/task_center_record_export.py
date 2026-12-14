"""Explicit exports of current read-only task summaries, never execution requests."""

RECORD_EXPORT_MARKUP = """
<section id="task-record-export" hidden aria-label="任务摘要导出">
<button id="task-record-download" type="button" disabled>导出当前任务摘要</button>
<p id="task-record-export-note" class="note" role="status">仅保存当前已读任务摘要，不含完整历史、费用明细或产物正文；不授予执行权限。摘要仍可能含已读敏感文本，请自行核对和保管。</p>
</section>
"""

RECORD_EXPORT_SCRIPT = r"""
recordExport=(()=>{
'use strict';
function updateHistory(current=false){
  try{taskHistory.show(current&&!busy&&selectionCurrent()?bound:null);}
  catch(error){try{taskHistory.clear();}catch(ignore){}}
}
const panel=$('task-record-export'),button=$('task-record-download'),note=$('task-record-export-note');
const empty={clear:()=>updateHistory(),select:()=>updateHistory(),commit:()=>updateHistory(),sync:()=>updateHistory()};
if(!panel||!button||!note){updateHistory();return empty;}
if(typeof TextEncoder==='undefined'||typeof TextDecoder==='undefined'||typeof performance==='undefined'||typeof performance.now!=='function'){
  panel.hidden=true;button.disabled=true;updateHistory();return empty;
}
const encoder=new TextEncoder(),decoder=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true});
const urls=typeof URL==='undefined'?null:URL;
const taskPattern=/^tc-[a-f0-9]{32}$/,sourcePattern=/^src-[a-f0-9]{24}$/;
const defaultNote='仅保存当前已读任务摘要，不含完整历史、费用明细或产物正文；不授予执行权限。摘要仍可能含已读敏感文本，请自行核对和保管。';
let page=null,bound=null,expiry=null,ownedURL='',urlTimer=null,notice='';
function fail(message){const error=Error(message);error.taskExportSafe=true;throw error;}
function object(value){if(!value||typeof value!=='object'||Array.isArray(value))fail('摘要记录格式无效，未生成下载。');return value;}
function value(row,key){
  if(!row||typeof row!=='object')fail('摘要记录格式无效，未生成下载。');
  const field=Object.getOwnPropertyDescriptor(row,key);
  if(!field)return undefined;
  if(!Object.prototype.hasOwnProperty.call(field,'value'))fail('摘要字段不是已读取的数据值，未生成下载。');
  return field.value;
}
function text(input,maximum,nullable=true){
  if(nullable&&(input===undefined||input===null))return null;
  if(typeof input!=='string'||input.length>maximum)fail('摘要文本格式或字节上限无效，未生成下载。');
  const bytes=encoder.encode(input);
  if(bytes.length>maximum||decoder.decode(bytes)!==input)fail('摘要文本编码或字节上限无效，未生成下载。');
  if(token&&input.includes(token))fail('摘要包含当前访问凭据，已拒绝导出；未生成下载。');
  return input;
}
function identity(input,pattern){if(typeof input!=='string'||!pattern.test(input))fail('任务或来源标识无效，未生成下载。');return input;}
function count(input,maximum,nullable=false){
  if(nullable&&(input===undefined||input===null))return null;
  if(typeof input!=='number'||!Number.isSafeInteger(input)||input<0||input>maximum)fail('摘要计数无效，未生成下载。');return input;
}
function flag(input){if(input===undefined||input===null)return null;if(typeof input!=='boolean')fail('摘要覆盖标记无效，未生成下载。');return input;}
function number(input){
  if(input===undefined||input===null)return null;
  if(typeof input!=='number'||!Number.isFinite(input)||input<0)fail('摘要耗时无效，未生成下载。');return input;
}
function list(input,maximum,project){
  if(input===undefined||input===null)return null;
  if(!Array.isArray(input)||input.length>maximum)fail('摘要记录数量超过上限，未生成下载。');
  const output=[];for(let index=0;index<input.length;index++)output.push(project(value(input,String(index))));return output;
}
function optional(row,key){const input=value(row,key);return input===null||input===undefined?null:object(input);}
function field(row,key){return row===null?undefined:value(row,key);}
function model(row){
  object(row);
  return {agent:text(value(row,'agent'),640),provider:text(value(row,'provider'),640),
    model:text(value(row,'model'),1024),thinking:text(value(row,'thinking'),128)};
}
function goal(row){object(row);return {goal_id:text(value(row,'goal_id'),512),acceptance:text(value(row,'acceptance'),320)};}
function feed(row){
  object(row);
  const error=value(row,'error');
  if(error!==undefined&&error!==null&&typeof error!=='string')fail('来源错误标记无效，未生成下载。');
  return {feed:text(value(row,'feed'),256,false),available:flag(value(row,'available')),
    truncated:flag(value(row,'truncated')),incomplete:flag(value(row,'incomplete')),
    malformed:count(value(row,'malformed'),512,true),records:count(value(row,'records'),512,true),
    error_reported:error===undefined||error===null?null:error.length>0};
}
function summary(row){
  object(row);
  const flow=optional(row,'flow'),time=optional(row,'time'),scheduling=optional(row,'scheduling'),delivery=optional(row,'delivery');
  const step=text(field(flow,'last_observed_stage'),640),phase=text(value(row,'phase'),128);
  return {task_id:identity(value(row,'task_id'),taskPattern),source_id:identity(value(row,'source_id'),sourcePattern),
    title:text(value(row,'title'),960),project:text(value(row,'project'),512),kind:text(value(row,'kind'),128),
    run_id:text(value(row,'run_id'),640),local_task_id:text(value(row,'local_task_id'),640),
    status:text(value(row,'status'),320),phase,latest_step:step===null||step===''?phase:step,
    elapsed_wall_seconds:number(field(time,'elapsed_wall_seconds')),
    recorded_execution_status:text(field(scheduling,'execution_status'),320),
    recorded_merge_status:text(field(delivery,'merge_status'),320),
    goal_links:list(value(row,'goal_links'),128,goal),models:list(value(row,'llm'),8,model)};
}
function revokeURL(){
  if(urlTimer!==null)clearTimeout(urlTimer);urlTimer=null;
  if(ownedURL&&urls&&typeof urls.revokeObjectURL==='function')urls.revokeObjectURL(ownedURL);ownedURL='';
}
function reset(){
  if(expiry!==null)clearTimeout(expiry);expiry=null;page=null;bound=null;notice='';revokeURL();
}
function readable(){return typeof document!=='undefined'&&document.visibilityState==='visible'&&connected&&!authBlocked;}
function windowCurrent(){
  if(!page||!readable()||page.version!==requestVersion||page.credential!==token||page.source!==source.value)return false;
  const age=performance.now()-page.acceptedAt;
  return Number.isFinite(age)&&age>=0&&age<15000&&taskBrowser.current(page.request);
}
function selectionCurrent(){
  return !!bound&&windowCurrent()&&page.tasks.get(selected)===bound&&selected===value(bound,'task_id')&&
    !selectedGoal&&!selectedIntent&&!selectedRepair&&!selectedResource&&!selectedFeedback&&!selectedAttention;
}
function downloadable(){return typeof Blob!=='undefined'&&urls&&typeof urls.createObjectURL==='function'&&typeof urls.revokeObjectURL==='function';}
function eligible(){return !busy&&selectionCurrent()&&downloadable();}
function sync(){
  try{
    if(!readable()||page&&!windowCurrent())reset();
    panel.hidden=!selectionCurrent();button.disabled=!eligible();
  }catch(error){reset();panel.hidden=true;button.disabled=true;}
  note.textContent=notice||(!downloadable()?'浏览器缺少本地文件下载能力，摘要导出不可用。':defaultNote);
  updateHistory(true);
}
function clear(){reset();sync();}
function select(row){bound=row&&typeof row==='object'&&!Array.isArray(row)?row:null;notice='';revokeURL();sync();}
function metadata(view){
  const browse=object(value(view,'browse')),observed=count(value(view,'observed_task_count'),163840);
  if(value(view,'schema_version')!==1||value(view,'window_only')!==true||value(browse,'window_only')!==true)
    fail('任务窗口契约无效，摘要导出不可用。');
  const matched=count(value(browse,'matched_count'),163840),returned=count(value(browse,'returned_count'),200);
  const omitted=count(value(view,'omitted_tasks'),163840),revision=text(value(browse,'window_revision'),67,false);
  if(matched>observed||returned>matched||returned!==value(view,'tasks').length||omitted!==observed-returned||!/^tw-[a-f0-9]{64}$/.test(revision))
    fail('任务窗口覆盖不匹配，摘要导出不可用。');
  return {observed_at:text(value(view,'generated_at'),128,false),window_revision:revision,
    observed_task_count:observed,matched_count:matched,returned_count:returned,omitted_tasks:omitted};
}
function commit(view,request,version){
  try{
    if(version!==requestVersion||!readable()||!taskBrowser.current(request))return;
    const rows=value(view,'tasks'),sources=value(view,'sources');
    if(!Array.isArray(rows)||rows.length>200||!Array.isArray(sources)||sources.length>64)fail('任务窗口数量无效，摘要导出不可用。');
    const tasks=new Map(),origins=new Map();
    for(const row of sources){object(row);const id=identity(value(row,'source_id'),sourcePattern);if(origins.has(id))fail('来源窗口重复，摘要导出不可用。');origins.set(id,row);}
    for(const row of rows){
      object(row);
      const id=identity(value(row,'task_id'),taskPattern),origin=identity(value(row,'source_id'),sourcePattern);
      if(tasks.has(id)||!origins.has(origin))fail('任务来源窗口不匹配，摘要导出不可用。');tasks.set(id,row);
    }
    const window=metadata(view),acceptedAt=performance.now();
    if(!Number.isFinite(acceptedAt)||acceptedAt<0)fail('浏览器无法核对摘要读取时间，导出不可用。');
    if(expiry!==null)clearTimeout(expiry);revokeURL();
    page={tasks,origins,window,request,version,credential:token,source:source.value,acceptedAt};notice='';
    const observed=page;expiry=setTimeout(()=>{if(page===observed)clear();},15000);sync();
  }catch(error){reset();notice=error.taskExportSafe?error.message:'本次任务摘要无法安全导出，请刷新后重新核对。';sync();}
}
function projection(observed,row){
  const task=summary(row),origin=object(observed.origins.get(task.source_id)),analysis=optional(row,'analysis');
  return {schema:'abr.task-summary-export.v1',exported_at:new Date().toISOString(),task,
    window:observed.window,coverage:{source_id:task.source_id,source_feeds:list(value(origin,'coverage'),16,feed),
      partial_window:flag(field(analysis,'partial_window')),record_is_projection:true,history_is_bounded:true},
    verification:{goal_acceptance:'not_verified',note:'仅为已读取的摘要投影，执行状态和登记的验收声明不代表独立验收。模型字段为记录的请求配置，thinking不是provider确认。窗口计数仅属当前筛选的有界记录，未导出查询条件，不表示全量历史。'}};
}
function download(){
  let observed=null,row=null,anchor=null,createdURL='',initiated=false;
  try{
    if(!eligible())fail('当前任务摘要尚未重新核对，暂不能导出。');
    observed=page;row=bound;const serialized=JSON.stringify(projection(observed,row),null,2);
    if(encoder.encode(serialized).length>1024*1024)fail('摘要 JSON 超过 1048576 UTF-8 字节，未生成下载。');
    if(token&&serialized.includes(token))fail('摘要包含当前访问凭据，已拒绝导出；未生成下载。');
    if(!eligible()||page!==observed||bound!==row)fail('导出期间任务或连接已变化，未生成下载。');
    revokeURL();const url=urls.createObjectURL(new Blob([serialized],{type:'application/json;charset=utf-8'}));createdURL=url;ownedURL=url;
    anchor=document.createElement('a');anchor.href=url;anchor.download='abr-task-'+identity(value(row,'task_id'),taskPattern)+'.json';
    document.body.appendChild(anchor);
    if(!eligible()||page!==observed||bound!==row){revokeURL();fail('导出期间任务或连接已变化，未生成下载。');}
    anchor.click();initiated=true;
    if(ownedURL===url)urlTimer=setTimeout(()=>{if(ownedURL===url)revokeURL();},1000);
    if(page===observed&&bound===row)notice='已发起当前任务摘要 JSON 下载，请在浏览器完成保存；有界投影不代表完整历史或目标验收。';
  }catch(error){
    if(createdURL&&ownedURL===createdURL&&!initiated)revokeURL();
    if(!observed||page===observed&&bound===row)notice=error.taskExportSafe?error.message:'未能安全生成任务摘要下载，请重新核对。';
  }finally{if(anchor){try{anchor.remove();}catch(error){if(createdURL&&ownedURL===createdURL)revokeURL();}}sync();}
}
button.addEventListener('click',download);
if(typeof document.addEventListener==='function')document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='hidden')clear();});
if(typeof window!=='undefined'&&window.addEventListener)window.addEventListener('pagehide',clear);
sync();return {clear,select,commit,sync};
})();
"""
