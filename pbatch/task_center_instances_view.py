"""Bounded instance browser; navigation reuses task queries without granting control."""

INSTANCES_STYLE = """
#workspace-instances{margin:1rem 0;padding:1rem;border:1px solid #bbb;border-radius:.6rem;scroll-margin-top:.5rem;overflow-wrap:anywhere}
#instance-workspaces,#instance-processes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,20rem),1fr));gap:.65rem}
#workspace-instances article{border:1px solid #ddd;border-radius:.4rem;padding:.7rem;min-width:0}
#workspace-instances h3,#workspace-instances h4{margin:.25rem 0}#workspace-instances p{margin:.4rem 0}
#workspace-instances button{font-size:.9rem;margin:.2rem .3rem .2rem 0}
"""

INSTANCES_MARKUP = """
<section id="workspace-instances" aria-label="abr 实例与工作区" tabindex="-1" hidden>
<h2>abr 实例与工作区</h2>
<p class="note">选择工作区查看任务和历史；已登记进程单独展示。进程存在、心跳和账本状态均不证明任务仍在执行。</p>
<button id="instances-refresh" type="button">刷新实例与工作区</button>
<p id="instances-status" role="status">连接后点击刷新读取实例与工作区。</p>
<h3>已接入工作区</h3><div id="instance-workspaces"></div>
<h3>已登记 abr 进程 · 仅观察</h3><div id="instance-processes"></div>
<p id="instances-coverage" class="note"></p>
</section>
"""

INSTANCES_SCRIPT = r"""
instanceBrowser=(()=>{
'use strict';
const panel=$('workspace-instances'),opener=$('instances-open'),reload=$('instances-refresh'),status=$('instances-status');
const workspaces=$('instance-workspaces'),processes=$('instance-processes'),coverage=$('instances-coverage');
const noop={host:()=>{}};
if(!panel||!opener||!reload||!status||!workspaces||!processes||!coverage)return noop;
if(typeof TextEncoder==='undefined'||typeof TextDecoder==='undefined'){
  status.textContent='浏览器缺少有界读取支持，实例读取不可用。';reload.disabled=true;return noop;
}
const encoder=new TextEncoder(),cards=new Set();let generation=0,reader=null,active=true,acceptedAt=0;
function node(tag,text,kind){const item=document.createElement(tag);if(text!==undefined)item.textContent=text;if(kind)item.className=kind;return item;}
function bad(){throw Error('实例窗口契约无效，旧实例数据已清除。');}
function object(value){if(!value||typeof value!=='object'||Array.isArray(value))bad();return value;}
function text(value,max=16384){if(typeof value!=='string'||encoder.encode(value).length>max)bad();return value;}
function sourceId(value){if(!/^src-[a-f0-9]{24}$/.test(text(value,64)))bad();return value;}
function show(value){return value===null||value===undefined||value===''?'未追踪':String(value);}
function clear(note){
  generation++;if(reader)reader.abort();reader=null;acceptedAt=0;cards.clear();
  workspaces.replaceChildren();processes.replaceChildren();coverage.textContent='';status.textContent=note;
  reload.disabled=!active||!connected||authBlocked||!token;
}
function host(kind){
  if(!['credential','denied','scope','unavailable','pagehide'].includes(kind))return;
  if(kind==='pagehide')active=false;if(kind==='credential')active=true;if(kind==='scope')panel.hidden=true;
  clear(kind==='scope'?'项目范围已变化；请重新读取实例窗口。':'实例观察已清除；连接后点击刷新重新核对。');
}
function admit(value){
  object(value);if(value.schema_version!==1||value.window_only!==true||value.complete_inventory!==false||value.grants_execution!==false)bad();
  if(!Array.isArray(value.workspaces)||value.workspaces.length>64||!Array.isArray(value.processes)||value.processes.length>64||
    !Array.isArray(value.diagnostics)||value.diagnostics.length>512)bad();
  object(value.coverage);value.diagnostics.forEach(row=>text(row));const ids=new Set();
  value.workspaces.forEach(row=>{
    object(row);const id=sourceId(row.source_id);if(ids.has(id))bad();ids.add(id);
    text(row.name,512);text(row.workspace);text(row.data_dir);if(row.observation!==null)object(row.observation);
  });
  value.processes.forEach(row=>{
    object(row);if(!Number.isSafeInteger(row.pid)||row.pid<=0||row.pid>2147483647||row.controllable!==false)bad();
    ['host','workspace','mode','session','registered_status','presence'].forEach(key=>text(row[key]));
    if(!Array.isArray(row.source_ids)||row.source_ids.length>64||new Set(row.source_ids).size!==row.source_ids.length)bad();
    row.source_ids.forEach(id=>{if(!ids.has(sourceId(id)))bad();});
  });return value;
}
function current(target){return active&&target.generation===generation&&target.credential===token&&connected&&!authBlocked&&!document.hidden;}
function navigate(card){
  if(!current(card.target)||!acceptedAt||Date.now()-acceptedAt>30000||!cards.has(card)||!card.parent.contains(card.button)){
    status.textContent='实例观察已变化或超过 30 秒；请刷新后重新选择工作区。';return;
  }
  if(typeof taskBrowser.openSource!=='function'){status.textContent='任务分类读取不可用，请使用项目选择器。';return;}
  taskBrowser.openSource(card.id,card.lifecycle,card.name);
}
function link(parent,row,lifecycle,target){
  const button=node('button',lifecycle==='history'?'查看历史任务':'查看任务',lifecycle==='history'?'instance-history':'instance-tasks');button.type='button';
  const card={button,parent,id:row.source_id,name:row.name,lifecycle,target};cards.add(card);
  button.addEventListener('click',()=>navigate(card));parent.appendChild(button);
}
function observation(parent,value){
  if(!value){parent.appendChild(node('p','此来源没有工作区阶段汇总；可继续查看已接入任务。','note'));return;}
  const last=typeof value.last_stage==='string'?value.last_stage:'未追踪';
  parent.appendChild(node('p','最近记录阶段：'+last));
  parent.appendChild(node('p','运行进程身份未核验；阶段记录不代表仍在执行。','note'));
}
function render(value,target){
  const names=new Map(value.workspaces.map(row=>[row.source_id,row]));
  value.workspaces.forEach(row=>{
    const article=node('article');article.appendChild(node('h4',row.name));
    article.appendChild(node('p','已接入工作区 · '+(row.workspace||row.data_dir)));
    observation(article,row.observation);link(article,row,'all',target);link(article,row,'history',target);workspaces.appendChild(article);
  });
  if(!value.workspaces.length)workspaces.appendChild(node('p','本次成功读取的来源窗口没有已接入工作区；未登记目录的历史不会自动出现。'));
  value.processes.forEach(row=>{
    const article=node('article');article.appendChild(node('h4','PID '+row.pid+' · '+show(row.mode)));
    article.appendChild(node('p',show(row.workspace)));article.appendChild(node('p','会话：'+show(row.session)));
    article.appendChild(node('p','登记状态：'+show(row.registered_status)+'；PID 观察：'+show(row.presence)));
    article.appendChild(node('p','仅观察 · 未提供控制通道，不能在此取消或接管。','note'));
    row.source_ids.forEach(id=>{link(article,names.get(id),'all',target);link(article,names.get(id),'history',target);});
    if(!row.source_ids.length)article.appendChild(node('p','此进程的工作区尚未匹配已接入来源，无法关联任务。','note'));
    processes.appendChild(article);
  });
  if(!value.processes.length)processes.appendChild(node('p','本次登记窗口没有可展示的进程；不代表本机没有 abr 实例。'));
  coverage.textContent='有界来源：工作区 '+value.workspaces.length+' 项，进程 '+value.processes.length+' 条登记观察（可重复同一 PID）；不是全机或全历史清单。'+
    (value.diagnostics.length?' 读取提示：'+value.diagnostics.join('；'):'');
}
async function load(){
  panel.hidden=false;clear('正在读取实例与工作区…');
  if(!active||!connected||authBlocked||!token){status.textContent='请先输入访问令牌连接，再刷新实例与工作区。';return;}
  if(!taskBrowser.enabled||typeof taskBrowser.json!=='function'){status.textContent='浏览器缺少有界读取支持，实例读取不可用。';return;}
  const target={generation,credential:token},controller=new AbortController();reader=controller;reload.disabled=true;
  const timer=setTimeout(()=>controller.abort(),15000);
  try{
    const response=await fetch('/api/instances',{headers:{Authorization:'Bearer '+target.credential},cache:'no-store',signal:controller.signal});
    if(!current(target))return;
    if(response.status===401||response.status===403){
      token='';connected=false;authBlocked=true;stopPolling();requestVersion++;if(pending)pending.abort();pending=null;busy=false;
      clearView('认证失败，旧数据已清除。');noteDenied('实例读取认证失效');return;
    }
    if(!response.ok)throw Error('实例读取失败（HTTP '+response.status+'）');
    const value=admit(await taskBrowser.json(response));if(!current(target))return;
    acceptedAt=Date.now();render(value,target);status.textContent='已读取实例与工作区。点击任务或历史进入所选工作区；超过 30 秒请刷新。';
  }catch(error){
    if(!current(target))return;clear('实例读取不可用：'+(controller.signal.aborted?'请求超时或已取消':error.message));
  }finally{clearTimeout(timer);if(reader===controller){reader=null;reload.disabled=!active||!connected||authBlocked;}}
}
opener.addEventListener('click',()=>{panel.hidden=false;void load();});reload.addEventListener('click',()=>void load());
if(typeof window!=='undefined'&&window.addEventListener)window.addEventListener('pagehide',()=>host('pagehide'));
if(document.addEventListener)document.addEventListener('visibilitychange',()=>{if(document.hidden)clear('页面隐藏，旧实例观察已清除；回来后请刷新。');});
return {host};
})();
"""
