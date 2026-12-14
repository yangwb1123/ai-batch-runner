"""Bounded task record display driven only by the existing admitted selection."""

HISTORY_MARKUP = """
<details id="task-record-history" hidden><summary>最近记录与阶段</summary>
<p id="task-record-history-note" class="note" role="status">尚未选择当前已读任务。</p>
<ol id="task-record-history-list"></ol></details>
"""

HISTORY_STYLE = """
#task-record-history{margin:.75rem 0;overflow-wrap:anywhere;min-width:0}
#task-record-history-list{padding-left:1.5rem}
#task-record-history-list li{margin:.6rem 0;border-top:1px solid #ddd}
#task-record-history-list p{margin:.3rem 0;white-space:pre-wrap}
"""

HISTORY_SCRIPT = r"""
taskHistory=(()=>{
'use strict';
const panel=$('task-record-history'),note=$('task-record-history-note'),list=$('task-record-history-list');
const empty={show:()=>{},clear:()=>{}};
if(!panel||!note||!list)return empty;
const boundary='后台已去重投影，按返回顺序；最多 32 条，未返回数量未追踪。部分窗口为否也不代表全量历史；不是完整事件顺序、对话、进程活性或独立验收。';
function clear(){list.replaceChildren();panel.hidden=true;note.textContent='尚未选择当前已读任务。';}
function unavailable(){list.replaceChildren();panel.hidden=false;note.textContent='最近记录与阶段当前不可用；字段格式、编码或显示预算无法核对。';}
if(typeof TextEncoder==='undefined'||typeof TextDecoder==='undefined'||!document.createElement||
  typeof document.createElement('li').setAttribute!=='function'){
  clear();return {clear,show:row=>{if(row===null||row===undefined)clear();else unavailable();}};
}
const encoder=new TextEncoder(),decoder=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true});
function fail(){throw Error('Task record projection is unavailable');}
function object(row){if(!row||typeof row!=='object'||Array.isArray(row))fail();return row;}
function field(row,key){
  object(row);const descriptor=Object.getOwnPropertyDescriptor(row,key);
  if(!descriptor)return undefined;
  if(!Object.prototype.hasOwnProperty.call(descriptor,'value'))fail();return descriptor.value;
}
function text(input,maximum){
  if(input===null||input===undefined)return null;
  if(typeof input!=='string'||input.length>maximum)fail();
  const bytes=encoder.encode(input);if(bytes.length>maximum||decoder.decode(bytes)!==input)fail();return input;
}
function shown(input){return input===null||input===undefined||typeof input==='string'&&!input.trim()?'未追踪':String(input);}
function stamp(input){
  if(input===null||input===undefined)return null;
  if(typeof input!=='number'||!Number.isFinite(input)||Math.abs(input)>1e15)fail();return input;
}
function instant(input){
  if(input===null)return '未追踪';const date=new Date(input*1000);
  return Number.isFinite(date.getTime())?date.toISOString()+'（UTC）':String(input)+' Unix 秒（日期不可格式化）';
}
function attempt(input){
  if(input===null||input===undefined)return null;
  if(typeof input==='string')return text(input,1284);
  if(!Number.isSafeInteger(input)||input<0)fail();return input;
}
function partial(row){
  const analysis=field(row,'analysis');if(analysis===null||analysis===undefined)return null;
  const input=field(analysis,'partial_window');
  if(input===null||input===undefined)return null;if(typeof input!=='boolean')fail();return input;
}
function record(row){
  object(row);const reference=text(field(row,'record_ref'),32);
  if(reference!==null&&reference!==''&&!/^[a-f0-9]{32}$/.test(reference))fail();
  return {reference,ts:stamp(field(row,'ts')),feed:text(field(row,'feed'),256),
    status:text(field(row,'status'),320),stage:text(field(row,'stage'),640),
    phase:text(field(row,'phase'),128),attempt:attempt(field(row,'attempt'))};
}
function projection(row){
  const coverage=partial(row),input=field(row,'observations');
  if(input===null||input===undefined)return {coverage,records:null};
  if(!Array.isArray(input)||input.length>32)fail();
  const records=[];for(let index=0;index<input.length;index++){
    const descriptor=Object.getOwnPropertyDescriptor(input,String(index));
    if(!descriptor||!Object.prototype.hasOwnProperty.call(descriptor,'value'))fail();records.push(record(descriptor.value));
  }
  return {coverage,records};
}
function paragraph(parent,label,value){
  const node=document.createElement('p');node.textContent=label+value;parent.appendChild(node);
}
function renderRecord(row){
  const node=document.createElement('li');if(row.reference)node.setAttribute('data-record-ref',row.reference);
  paragraph(node,'时间：',instant(row.ts)+'；账本：'+shown(row.feed)+'；记录状态：'+shown(row.status));
  paragraph(node,'阶段：',shown(row.stage)+'；处理环节：'+shown(row.phase)+'；尝试／序列标记（记录值）：'+shown(row.attempt));
  paragraph(node,'记录引用：',shown(row.reference));return node;
}
function show(row){
  if(row===null||row===undefined){clear();return;}
  try{
    const view=projection(row),nodes=view.records===null?[]:view.records.map(renderRecord);
    const count=view.records===null?'未提供记录投影。':'本次返回 '+view.records.length+' 条记录（零条不代表无历史）。';
    const coverage=view.coverage===null?'未知':view.coverage?'是':'否';
    list.replaceChildren(...nodes);note.textContent=count+'部分窗口：'+coverage+'。'+boundary;panel.hidden=false;
  }catch(error){unavailable();}
}
clear();return {show,clear};
})();
"""
