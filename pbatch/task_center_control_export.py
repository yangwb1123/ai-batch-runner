"""Bounded, explicitly downloaded projections of an already verified detail read."""

EXPORT_MARKUP = """
<button id="wc-download" type="button" disabled>导出当前已读结果</button>
<p id="wc-export-note" class="note">下载 JSON 仅包含当前已读会话的有界片段及覆盖声明；不是完整历史或目标验收证明。正文仍需自行核对敏感内容。</p>
"""

EXPORT_SCRIPT = r"""
let exportObservation=null,exportURL='',exportTimer=null;
function exportCapable(){return typeof Blob!=='undefined'&&typeof URL!=='undefined'&&
  typeof URL.createObjectURL==='function'&&typeof URL.revokeObjectURL==='function';}
function revokeExport(){if(exportTimer)clearTimeout(exportTimer);exportTimer=null;if(exportURL)URL.revokeObjectURL(exportURL);exportURL='';}
function invalidateExport(){exportObservation=null;revokeExport();}
function canExport(){
  return exportCapable()&&fresh()&&!reading&&!writing&&!!detail&&!!exportObservation&&
    exportObservation.generation===sequence&&exportObservation.context===cfg.context&&
    exportObservation.credential===credential&&exportObservation.source===source.value&&
    exportObservation.session===selected&&detail.session_id===selected&&ui.session.value===selected&&
    sessions.some(row=>row.session_id===selected);
}
function eventProjection(event){
  const payload={};['state','status','reason','exit_code','success'].forEach(name=>{
    const value=event.payload[name];
    if(typeof value==='string')payload[name]=text(value,4096);
    else if(value===null||typeof value==='boolean'||typeof value==='number'&&Number.isFinite(value))payload[name]=value;
  });return {kind:text(event.kind,256,false),payload};
}
function exportProjection(row,observed){
  const c=row.coverage;
  return {schema:'abr.workspace-session-export.v1',observed_at:observed.observed_at,exported_at:new Date().toISOString(),
    source_id:cfg.source_id,session:{session_id:identity(row.session_id,mb),name:text(row.name,512),created_at:text(row.created_at,128),
      status:row.status,managed:true,last_job_id:row.last_job_id===undefined?null:row.last_job_id,error:text(row.error,4096)},
    active:{job_id:text(row.active_job_id,128),turn_id:text(row.active_turn_id,128),state:row.active_job_state,
      text:text(row.active_text,65536),text_is_excerpt:true},
    turns:row.turns.map(turn=>({job_id:identity(turn.job_id,job),turn_id:text(turn.turn_id,128),status:turn.status,
      prompt:text(turn.prompt,2048),prompt_is_excerpt:true,text:text(turn.text,16384),text_truncated:turn.text_truncated,reason:text(turn.reason,4096)})),
    events:row.events.map(eventProjection),coverage:{turns_returned:c.turns_returned,turns_available_in_manager_window:c.turns_available_in_manager_window,
      events_returned:c.events_returned,events_available_in_manager_window:c.events_available_in_manager_window,events_are_projection:true,history_is_bounded:true,reply_byte_limit:16384},
    verification:{goal_acceptance:'not_verified',note:'执行记录不是目标验收；仅保存当前已读有界片段，未额外读取历史。'}};
}
function downloadCurrent(){
  try{
    if(!canExport())throw Error('当前详情尚未重新核对，暂不能导出。');
    const observed=exportObservation,row=detail,serialized=JSON.stringify(exportProjection(row,observed),null,2);
    if(encoder.encode(serialized).length>1024*1024)throw Error('导出 JSON 超过 1048576 UTF-8 字节，未生成下载。');
    if(!canExport()||exportObservation!==observed||detail!==row)throw Error('导出期间会话或连接已变化。');
    revokeExport();const url=URL.createObjectURL(new Blob([serialized],{type:'application/json;charset=utf-8'}));exportURL=url;
    if(!canExport()||exportObservation!==observed||detail!==row){revokeExport();throw Error('导出期间会话或连接已变化。');}
    const anchor=document.createElement('a');anchor.href=url;anchor.download='abr-session-'+identity(row.session_id,mb)+'.json';
    document.body.appendChild(anchor);anchor.click();anchor.remove();
    exportTimer=setTimeout(()=>{if(exportURL===url)revokeExport();},1000);feedback='已导出当前已读结果；有界片段不代表完整历史或目标验收。';
  }catch(error){problem=error.message||'未能导出当前已读结果。';}render();
}
function renderExport(){
  ui.download.disabled=!canExport();
  ui.exportNote.textContent=exportCapable()?'下载 JSON 仅包含当前已读会话的有界片段及覆盖声明；不是完整历史或目标验收证明。正文仍需自行核对敏感内容。':
    '浏览器缺少本地文件下载能力，导出不可用；会话记录仍可在本页查看。';
}
ui.download.addEventListener('click',downloadCurrent);
"""
