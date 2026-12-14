'use strict';
// Share the established DOM/transport harness, keeping all its old tests untouched.
const overviewFS=require('node:fs'),overviewPath=require('node:path');
const overviewBase=overviewFS.readFileSync(overviewPath.join(__dirname,'local_draft_files_browser.js'),'utf8');
const overviewBoundary='async function roundtrip(){';
if(overviewBase.split(overviewBoundary).length!==2)throw Error('Draft model boundary changed');
const overviewInstall="vm.runInContext('let workspaceControl;'+input.script";
const overviewPrefix=overviewBase.split(overviewBoundary)[0].replace(overviewInstall,'installOverviewDOM();\n'+overviewInstall);
const overviewCases=overviewFS.readFileSync(__filename,'utf8').split('// OVERVIEW CASES\n')[1];
Function('require','__filename','__dirname',overviewPrefix+overviewCases)(require,__filename,__dirname);
return;
// OVERVIEW CASES
function installOverviewDOM(){
 Object.defineProperty(Element.prototype,'options',{get(){return this.children.filter(row=>row.tagName==='OPTION');}});
 Element.prototype.remove=function(){
  if(this._parent)this._parent.children=this._parent.children.filter(child=>child!==this);this._parent=null;
  if(all(this).includes(document.activeElement))document.activeElement=document.body;
 };
 Element.prototype.appendChild=function(child){child.remove();this.children.push(child);child._parent=this;return child;};
 Element.prototype.replaceChildren=function(...children){for(const child of [...this.children])child.remove();this._text='';for(const child of children)this.appendChild(child);};
 ids['wc-session'].tagName='SELECT';
 if(input.mode==='old_dom')for(const id of ['wc-sessions-overview','wc-sessions-note','wc-sessions-list'])delete ids[id];
}
const basicSummary=summary,basicDetail=detail,basicConfiguration=configuration;
const privateReply='DETAIL REPLY, NEVER PREFETCH OR INCLUDE IN OVERVIEW';
function row(id=sessionId,status='idle'){return {...basicSummary(id),name:'session '+id.slice(-4),status,
 can_send:status==='idle',can_cancel:false,can_close:status==='idle',controllable:status==='idle'};}
let rows=[row(),row(secondSession)],heldDetail=null,heldPost=null,lostAction='',withReply=false;
summary=id=>JSON.parse(JSON.stringify(rows.find(item=>item.session_id===(id||sessionId))||row(id)));
detail=id=>({...basicDetail(id),active_text:'DETAIL ACTIVE TEXT',turns:withReply?[{job_id:jobId,turn_id:'turn-record',
 status:'completed',prompt:'PRIVATE PROMPT',prompt_is_excerpt:true,text:privateReply,text_truncated:false,reason:''}]:[],
 coverage:{turns_returned:withReply?1:0,turns_available_in_manager_window:withReply?1:0,
  events_returned:0,events_available_in_manager_window:0,history_is_bounded:true,reply_byte_limit:16384}});
configuration=()=>({...basicConfiguration(),limits:{...basicConfiguration().limits,sessions:8},
 capacity:{active_sessions:Math.min(8,rows.filter(item=>item.status!=='closed').length),session_limit:8,
 retained_sessions:Math.min(8,rows.length),retained_limit:8,retired_sessions:0}});
const initialFetch=context.fetch;
context.fetch=async(path,options)=>{
 const method=options.method||'GET',id=path.split('/').pop();
 if(method==='GET'&&(path.endsWith('/sessions')||/^mb-/.test(id))){
  requests.push({path,method,body:'',headers:{...options.headers}});
  const data=path.endsWith('/sessions')?JSON.parse(JSON.stringify(rows)):detail(id);
  if(heldDetail&&id===heldDetail.id)return new Promise(resolve=>heldDetail.releases.push(()=>resolve(response(data))));
  return response(data);
 }
 if(method==='POST'){
  const action=path.endsWith('/turn')?'send':path.endsWith('/cancel')?'cancel':'close',target=path.split('/')[4];
  const record={path,method,body:options.body,headers:{...options.headers}};requests.push(record);sendCount++;
  const key=options.headers['Idempotency-Key'],result=action==='close'?{session_id:target,status:'closing'}:
   {session_id:target,job_id:jobId,turn_id:'',state:action==='cancel'?'interrupting':'running'};
  const receipt={request_id:key,body_sha256:createHash('sha256').update(options.body).digest('hex'),action,target,
   status:'completed',http_status:202,result,error:null};receipts.set(key,receipt);
  if(lostAction===action){hiddenReceipt=key;throw Error('synthetic lost '+action+' response');}
  if(heldPost)return new Promise(resolve=>heldPost.push(()=>resolve(response(receipt,202))));return response(receipt,202);
 }
 return initialFetch(path,options);
};
function all(element){return element?[element,...element.children.flatMap(all)]:[];}
function cards(){return all(ids['wc-sessions-list']).filter(element=>String(element.className||'').split(/\s+/).includes('wc-session-card'));}
function card(id){const found=cards().filter(element=>element.textContent.includes(id));assert.equal(found.length,1,'one literal card for '+id);return found[0];}
function view(id){const found=all(card(id)).filter(element=>String(element.className||'').split(/\s+/).includes('wc-session-view'));assert.equal(found.length,1);return found[0];}
function overview(){assert(ids['wc-session'].options.some(option=>option.value===sessionId),'valid native session options missing');
 assert(ids['wc-sessions-overview'],'已读取受管会话后缺少会话总览入口');assert(ids['wc-sessions-list']);}
function detailReads(){return requests.filter(item=>item.method==='GET'&&/\/sessions\/mb-/.test(item.path));}
async function settled(){await until(()=>!ids['wc-access'].textContent.includes('正在重新核对'));}
async function chooseView(id){view(id).click();await until(()=>ids['wc-current'].textContent.includes(id));await settled();}
function retained(){return ids['wc-retained-body'].textContent;}
async function initial(){
 overview();assert.equal(cards().length,2);assert.equal(ids['wc-session'].value,'');assert.equal(detailReads().length,0);
 assert.deepEqual(requests.map(item=>item.path),['/api/workspace-control/context','/api/workspace-control/sessions',
  '/api/workspace-control/requests','/api/workspace-control/context']);
 assert(!ids['wc-current'].textContent);assert(!view(sessionId).disabled);assert(!view(secondSession).disabled);
 assert(/窗口|当前服务/.test(ids['wc-sessions-note'].textContent));noWrites();
}
async function oldDOM(){
 assert(!ids['wc-sessions-overview']);assert(!ids['wc-create'].disabled);assert(ids['wc-session'].options.some(option=>option.value===sessionId));
 await select();await settled();editor('old panel draft');await ready(file('file addition'));apply();
 assert.equal(ids['wc-prompt'].value,'old panel draft\n\nfile addition');assert(!ids['wc-send'].disabled);noWrites();
}
async function countCase(count){rows=Array.from({length:count},(_,index)=>row('mb-'+String(index+10).repeat(16)));await refresh();
 assert(ids['wc-sessions-overview']);assert.equal(cards().length,count);assert.equal(ids['wc-session'].value,'');assert.equal(detailReads().length,0);noWrites();}
async function statuses(){
 const states=['starting','idle','running','error','closed','closing','close_unknown','idle'];
 const labels=['启动中','空闲','运行中','会话异常','已关闭','等待确认关闭','关闭结果未知','空闲'];
 rows=states.map((state,index)=>({...row('mb-'+String(index+10).repeat(16),state),error:index===3?'literal exception <script>never</script>':'',
  active_job_id:index===2?jobId:'',active_turn_id:index===2?'turn-active':'',active_job_state:index===2?'running':'',
  can_send:false,can_cancel:false,can_close:false,controllable:false}));delete rows[0].can_close;delete rows[0].last_job_id;
 await refresh();assert.equal(cards().length,8);for(const [index,item] of rows.entries()){
  assert(card(item.session_id).textContent.includes(item.session_id));assert(card(item.session_id).textContent.includes(labels[index]));}
 assert(card(rows[2].session_id).textContent.includes(jobId)&&card(rows[2].session_id).textContent.includes('turn-active'));
 assert(card(rows[3].session_id).textContent.includes('literal exception <script>never</script>'));
 assert(/false|否/.test(card(rows[1].session_id).textContent));assert(/未追踪/.test(card(rows[0].session_id).textContent));noWrites();
}
async function activeStates(){
 const labels={queued:'已排队',running:'运行中',interrupting:'取消请求处理中',completed:'已记录完成',failed:'已记录失败',cancelled:'已记录取消终态',unknown:'结果未知'};
 for(const [state,label] of Object.entries(labels)){rows[0]={...row(),status:'running',active_job_id:jobId,active_turn_id:'active-turn',active_job_state:state};
  await refresh();const value=card(sessionId).textContent;assert(value.includes(jobId)&&value.includes('active-turn')&&value.includes(label));}noWrites();
}
async function literal(){
 const name='<script>window.overviewExecuted=true</script><img src=https://probe.invalid/session>Δ🙂'+'a'.repeat(300);
 rows[0]={...rows[0],name,error:'<img src=probe.invalid/error>',prompt:'DO NOT PROJECT PROMPT',text:privateReply};await refresh();
 assert(card(sessionId).textContent.includes(name));assert(!ids['wc-sessions-list'].textContent.includes(privateReply));
 assert(!ids['wc-sessions-list'].textContent.includes('DO NOT PROJECT PROMPT'));assert.equal(detailReads().length,0);noWrites();
}
async function switchCase(){
 await chooseView(sessionId);editor('discard only on explicit switch');await ready(file('private file preview'));
 ids['wc-confirm-close'].checked=true;ids['wc-confirm-close'].emit('change');ids['wc-discard-draft'].checked=true;ids['wc-discard-draft'].emit('change');
 const before=detailReads().length,start=requests.length;await chooseView(secondSession);assert.equal(ids['wc-session'].value,secondSession);
 assert.deepEqual(requests.slice(start).map(item=>item.path),['/api/workspace-control/context','/api/workspace-control/sessions',
  '/api/workspace-control/sessions/'+secondSession,'/api/workspace-control/requests','/api/workspace-control/context']);
 assert.equal(ids['wc-prompt'].value,'');assert(ids['wc-draft-preview-box'].hidden);assert(!ids['wc-confirm-close'].checked&&!ids['wc-discard-draft'].checked);
 assert.equal(detailReads().length,before+1);await chooseView(sessionId);assert.equal(ids['wc-prompt'].value,'');noWrites();
}
async function sameSelected(reply=false){
 withReply=reply;await chooseView(sessionId);editor('keep latest draft');
 if(reply){all(ids['wc-current']).find(element=>element.className==='wc-reply-draft').click();preview('edited reply preview');}
 else await ready(file('file preview'));
 ids['wc-confirm-close'].checked=true;ids['wc-confirm-close'].emit('change');ids['wc-discard-draft'].checked=true;ids['wc-discard-draft'].emit('change');
 const before=requests.length,value=ids['wc-draft-preview'].value;assert(view(sessionId).textContent.includes('正在查看'));
 view(sessionId).emit('click');assert.equal(requests.length,before);assert.equal(ids['wc-prompt'].value,'keep latest draft');
 assert.equal(ids['wc-draft-preview'].value,value);assert(!ids['wc-draft-preview-box'].hidden);assert(ids['wc-confirm-close'].checked&&ids['wc-discard-draft'].checked);noWrites();
}
async function refreshFocus(change=false){
 await chooseView(sessionId);editor('keep draft');await ready(file('keep file preview'));const button=view(secondSession);
 ids['wc-sessions-overview'].open=true;button.focus();heldContext=[];evaluate("workspaceControl.host('tasks')");await until(()=>heldContext.length===1);
 assert(!button.disabled,'reading must not drop focused overview button');assert.equal(document.activeElement,button);
 if(change)rows[1]={...rows[1],status:'error',error:'new literal status'};
 const release=heldContext[0];heldContext=null;release();await settled();assert.equal(view(secondSession),button);
 assert.equal(document.activeElement,button);assert(ids['wc-sessions-overview'].open);assert.equal(ids['wc-prompt'].value,'keep draft');
 assert.equal(ids['wc-draft-preview'].value,'keep file preview');if(change)assert(card(secondSession).textContent.includes('new literal status'));noWrites();
}
async function readingSwitch(){
 await chooseView(sessionId);heldDetail={id:sessionId,releases:[]};evaluate("workspaceControl.host('tasks')");await until(()=>heldDetail.releases.length===1);
 const release=heldDetail.releases[0];assert(!view(secondSession).disabled);await chooseView(secondSession);
 heldDetail=null;release();await pause();await pause();assert.equal(ids['wc-session'].value,secondSession);assert(ids['wc-current'].textContent.includes(secondSession));noWrites();
}
async function removed(){const old=view(secondSession);rows=[rows[0]];await refresh();const before=requests.length;old.emit('click');
 assert.equal(requests.length,before);assert.equal(ids['wc-session'].value,'');assert.equal(cards().length,1);noWrites();}
async function removedReappears(){
 const old=view(secondSession);rows=[rows[0]];await refresh();rows.push(row(secondSession));await refresh();
 const before=requests.length;old.emit('click');assert.equal(requests.length,before);assert.equal(ids['wc-session'].value,'');
 assert.notEqual(view(secondSession),old);await chooseView(secondSession);noWrites();
}
async function movedButton(){
 const old=view(secondSession),parent=all(card(secondSession)).find(element=>element.children.includes(old));assert(parent);
 parent.children=parent.children.filter(element=>element!==old);card(sessionId).appendChild(old);const before=requests.length;
 old.emit('click');assert.equal(requests.length,before);assert.equal(ids['wc-session'].value,'');noWrites();
}
async function optionForgery(duplicate=false){
 const old=view(secondSession),option=new Element('option');option.value=secondSession;
 ids['wc-session'].children=ids['wc-session'].children.filter(item=>duplicate||item.value!==secondSession);ids['wc-session'].appendChild(option);
 const before=requests.length;old.emit('click');assert.equal(requests.length,before);assert.equal(ids['wc-session'].value,'');noWrites();
}
async function stale(kind){
 const old=view(sessionId);
 if(kind==='navigation')await chooseView(secondSession);
 else if(kind==='context'){epoch='context-'+'b'.repeat(32);await refresh();await refresh();}
 else if(kind==='credential'){evaluate("token='new-synthetic-token';workspaceControl.host('credential')");await refresh();}
 else{const start=requests.length;ids.source.value='src-'+'b'.repeat(24);evaluate("workspaceControl.host('scope')");
  await until(()=>requests.length===start+4);await pause();}
 const before=requests.length,selection=ids['wc-session'].value;old.emit('click');await pause();assert.equal(requests.length,before);assert.equal(ids['wc-session'].value,selection);noWrites();
}
async function unavailable(kind){
 const old=view(secondSession);editor('keep editor');
 if(kind==='expired')advance(15001);
 else if(kind==='hidden'){document.visibilityState='hidden';document.hidden=true;emit(documentEvents,'visibilitychange');}
 else emit(windowEvents,'pagehide');
 const before=requests.length;old.emit('click');await pause();assert.equal(requests.length,before);assert.notEqual(ids['wc-session'].value,secondSession);noWrites();
}
async function badList(kind){
 const old=view(sessionId);
 if(kind==='over_limit')rows=Array.from({length:9},(_,index)=>row('mb-'+String(index+10).repeat(16)));
 else if(kind==='duplicate_session')rows=[row(),row()];else context.fetch=async()=>{throw Error('synthetic failed read');};
 await refresh();assert.equal(cards().length,0);assert(ids['wc-problem'].textContent);const before=requests.length;old.emit('click');assert.equal(requests.length,before);noWrites();
}
async function writingCase(){
 await chooseView(sessionId);editor('send original');const old=view(secondSession);heldPost=[];ids['wc-send-form'].emit('submit');await until(()=>heldPost.length===1);
 assert(old.disabled);const before=requests.length;old.emit('click');assert.equal(requests.length,before);assert.equal(ids['wc-session'].value,sessionId);
 const release=heldPost[0];heldPost=null;release();await until(()=>!ids['wc-create'].disabled);assert.equal(sendCount,1);
}
async function unknown(action){
 if(action==='cancel')rows[0]={...rows[0],status:'running',can_send:false,can_close:false,can_cancel:true,active_job_id:jobId,active_job_state:'running'};
 await chooseView(sessionId);lostAction=action;
 if(action==='send'){editor('fixed original request');ids['wc-send-form'].emit('submit');}
 else if(action==='cancel'){ids['wc-confirm-cancel'].checked=true;ids['wc-confirm-cancel'].emit('change');ids['wc-cancel'].emit('click');}
 else{ids['wc-confirm-close'].checked=true;ids['wc-confirm-close'].emit('change');ids['wc-close'].emit('click');}
 const field=action==='cancel'?'wc-cancel-retained-body':'wc-retained-body',lookup=action==='cancel'?'wc-cancel-lookup':'wc-lookup';
 await until(()=>ids[field].textContent.includes('request_id')&&!ids[lookup].disabled);await settled();
 const original=ids[field].textContent,sent=requests.find(item=>item.method==='POST');assert.equal(JSON.parse(original).target,sessionId);
 assert(!view(secondSession).disabled,'unknown operation must not prevent read-only selection');await chooseView(secondSession);
 assert.equal(ids[field].textContent,original);assert(ids['wc-send'].disabled);assert.equal(sendCount,1);
 assert.equal(JSON.parse(original).request_id,sent.headers['Idempotency-Key']);assert.deepEqual(JSON.parse(original).body,JSON.parse(sent.body));
}
async function main(){
 await refresh();
 const cases={initial,old_dom:oldDOM,empty:()=>countCase(0),one:()=>countCase(1),eight:()=>countCase(8),statuses,active_states:activeStates,literal,switch:switchCase,
  same_selected:()=>sameSelected(false),same_reply:()=>sameSelected(true),refresh_focus:()=>refreshFocus(false),status_focus:()=>refreshFocus(true),
  reading_switch:readingSwitch,removed,removed_reappears:removedReappears,moved_button:movedButton,forged_option:()=>optionForgery(false),duplicate_option:()=>optionForgery(true),writing:writingCase};
 if(input.mode.startsWith('stale_'))await stale(input.mode.slice(6));
 else if(['expired','hidden','pagehide'].includes(input.mode))await unavailable(input.mode);
 else if(['over_limit','duplicate_session','read_failure'].includes(input.mode))await badList(input.mode);
 else if(input.mode.startsWith('unknown_'))await unknown(input.mode.slice(8));else await cases[input.mode]();
 assert(!requests.some(item=>item.path.includes('synthetic-local-token')));
 console.log(JSON.stringify({result:'passed',model_only:true,tokens_in_urls:false,mode:input.mode}));
}
main().catch(error=>{console.error(error.stack);process.exitCode=1;});
