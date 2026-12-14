"""Literal source coverage from the current admitted task page, never filesystem access."""

SOURCES_MARKUP = """
<section id="task-source-coverage" aria-label="项目来源与记录覆盖"><h3>项目来源与记录覆盖</h3>
<p id="task-source-coverage-note" class="note" role="status">尚未读取来源与记录覆盖。</p>
<p class="note">文件可读不代表 Agent 在线或目标验收。切换来源会清除选择和未发送草稿，请先保存；
执行工作区不变。其它目录用 abr ops sources add 显式登记。</p>
<div id="task-source-coverage-list"></div></section>
"""

SOURCES_STYLE = """
#source{box-sizing:border-box;max-width:calc(100% - 3rem)}
#task-source-coverage-list article{border-top:1px solid #ddd;padding:.5rem 0;overflow-wrap:anywhere}
#task-source-coverage-list p{margin:.35rem 0;white-space:pre-wrap}
#task-source-coverage-list li{margin:.6rem 0}
"""

SOURCES_SCRIPT = r"""
sourceCoverage=(()=>{
'use strict';
const panel=$('task-source-coverage'),note=$('task-source-coverage-note'),list=$('task-source-coverage-list');
const empty={clear:()=>{},commit:()=>{},sync:()=>{}};
if(!panel||!note||!list)return empty;
if(typeof TextEncoder==='undefined'||typeof TextDecoder==='undefined'||!document.createElement||
  typeof document.createElement('article').setAttribute!=='function'){
  note.textContent='浏览器缺少安全的来源展示能力；来源覆盖当前不可用。';return empty;
}
const encoder=new TextEncoder(),decoder=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true});
const pattern=/^src-[a-f0-9]{24}$/;
let page=null,buttons=[];
function fail(){throw Error('来源覆盖字段无效或超过显示预算；本面板当前不可用。');}
function object(row){if(!row||typeof row!=='object'||Array.isArray(row))fail();return row;}
function field(row,key){
  if(!row||typeof row!=='object')fail();const descriptor=Object.getOwnPropertyDescriptor(row,key);
  if(!descriptor)return undefined;
  if(!Object.prototype.hasOwnProperty.call(descriptor,'value'))fail();return descriptor.value;
}
function text(value,maximum,optional=true){
  if(optional&&(value===undefined||value===null))return null;
  if(typeof value!=='string'||value.length>maximum)fail();
  const bytes=encoder.encode(value);if(bytes.length>maximum||decoder.decode(bytes)!==value)fail();return value;
}
function count(value){
  if(value===undefined||value===null)return null;
  if(!Number.isSafeInteger(value)||value<0||value>512)fail();return value;
}
function flag(value){if(value===undefined||value===null)return null;if(typeof value!=='boolean')fail();return value;}
function feed(row){
  object(row);
  const error=text(field(row,'error'),4096);
  const name=text(field(row,'feed'),256,false);if(!name)fail();
  return {name,available:flag(field(row,'available')),records:count(field(row,'records')),
    truncated:flag(field(row,'truncated')),incomplete:flag(field(row,'incomplete')),
    malformed:count(field(row,'malformed')),error:error===null?null:error!==''};
}
function origin(row){
  object(row);
  const id=text(field(row,'source_id'),28,false);if(!pattern.test(id))fail();
  const name=text(field(row,'name'),512,false),runtime=text(field(row,'data_dir'),16384),workspace=text(field(row,'workspace'),16384);
  if(!name)fail();const coverage=field(row,'coverage');let feeds=null;
  if(coverage!==undefined&&coverage!==null){
    if(!Array.isArray(coverage)||coverage.length>16)fail();feeds=[];const names=new Set();
    for(let index=0;index<coverage.length;index++){
      const value=feed(field(coverage,String(index)));if(names.has(value.name))fail();names.add(value.name);feeds.push(value);
    }
  }
  return {id,name,runtime,workspace,feeds};
}
function current(expected){
  return !!expected&&page===expected&&connected&&!authBlocked&&!!token&&!busy&&
    document.visibilityState==='visible'&&expected.version===requestVersion&&expected.credential===token&&
    expected.source===source.value&&taskBrowser.current(expected.request);
}
function optionExists(id){
  const options=source.options;if(!options||!Number.isSafeInteger(options.length)||options.length>65)return false;
  for(let index=0;index<options.length;index++)if(options[index].value===id)return true;return false;
}
function selectable(expected,id){
  return current(expected)&&typeof Event==='function'&&typeof source.dispatchEvent==='function'&&
    expected.ids.has(id)&&source.value!==id&&optionExists(id);
}
function select(expected,id){
  if(!selectable(expected,id))return;
  source.value=id;
  if(source.value!==id)return;
  source.dispatchEvent(new Event('change',{bubbles:true}));
}
function sync(){for(const row of buttons)row.button.disabled=!selectable(row.page,row.id);}
function clear(message='来源覆盖当前不可用；等待重新核对本次任务窗口。'){
  for(const row of buttons)row.button.disabled=true;
  page=null;buttons=[];list.replaceChildren();note.textContent=message;
}
function node(tag,value){const element=document.createElement(tag);if(value!==undefined)element.textContent=value;return element;}
function shown(value){return value===null?'未知':String(value);}
function boolean(value){return value===null?'未知':value?'是':'否';}
function line(parent,label,value){parent.appendChild(node('p',label+'：'+value));}
function renderFeed(value){
  const item=node('li');item.setAttribute('data-feed',value.name);
  const state=value.error===true?'读取错误':value.available===true?'已读取记录文件':
    value.available===false?(value.error===false?'未发现记录文件':'未读取记录文件（原因未知）'):'记录文件可读性未知';
  line(item,value.name,state);line(item,'读取错误标志',value.error===null?'未知':value.error?'有':'无');
  line(item,'已读取记录数，非任务数',shown(value.records));
  line(item,'截断',boolean(value.truncated));line(item,'末尾未完成记录',boolean(value.incomplete));
  line(item,'损坏或拒绝记录数',shown(value.malformed));return item;
}
function card(value,expected){
  const article=node('article');article.setAttribute('data-source-id',value.id);
  article.appendChild(node('h3',value.name));line(article,'来源 ID',value.id);
  line(article,'运行目录',value.runtime===null?'未知':value.runtime||'未声明');
  line(article,'工作区',value.workspace===null?'未知':value.workspace||'未声明');
  if(value.feeds===null)line(article,'记录覆盖','未知：服务未提供覆盖记录。');
  else if(!value.feeds.length)line(article,'记录覆盖','本次未返回 feed 覆盖记录，不代表没有任务。');
  else{const feeds=node('ul');value.feeds.forEach(row=>feeds.appendChild(renderFeed(row)));article.appendChild(feeds);}
  const button=node('button','查看此来源任务');button.type='button';button.disabled=true;
  button.addEventListener('click',()=>select(expected,value.id));buttons.push({button,page:expected,id:value.id});
  article.appendChild(button);return article;
}
function commit(view,request,version){
  try{
    if(version!==requestVersion||!connected||authBlocked||!token||document.visibilityState!=='visible'||
      !taskBrowser.current(request))return;
    object(view);if(field(view,'schema_version')!==1||field(view,'window_only')!==true)fail();
    const incoming=field(view,'sources');if(!Array.isArray(incoming)||incoming.length>64)fail();
    const rows=[],ids=new Set();
    for(let index=0;index<incoming.length;index++){
      const row=origin(field(incoming,String(index)));if(ids.has(row.id)||source.value&&row.id!==source.value)fail();
      ids.add(row.id);rows.push(row);
    }
    const next={rows,ids,request,version,credential:token,source:source.value};
    clear();page=next;
    const cards=rows.map(row=>card(row,next));list.replaceChildren(...cards);
    note.textContent=(next.source?'当前来源筛选：':'本次已读来源窗口：')+rows.length+
      ' 个来源；不是全项目目录。'+
      (next.source?'本面板只显示本次筛选；切回所有已接入项目后可核对本次来源窗口。':'')+
      '记录数是已读取的 JSONL 记录数，不是任务数；未知不等于零。';sync();
  }catch(error){clear('来源覆盖字段无效或超过显示预算；本面板当前不可用，请刷新后核对。');}
}
if(typeof document.addEventListener==='function')document.addEventListener('visibilitychange',()=>{
  if(document.visibilityState!=='visible')clear();
});
if(typeof window!=='undefined'&&window.addEventListener)window.addEventListener('pagehide',()=>clear());
return {clear,commit,sync};
})();
"""
