'use strict';
// In-memory DOM/HTTP model. This is not real-browser or provider acceptance.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {webcrypto,createHash}=require('node:crypto');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
class Element{
 constructor(tag){this.tagName=tag;this.children=[];this.listeners={};this.value='';this.hidden=false;this.disabled=false;this.checked=false;this._text='';}
 set textContent(value){this._text=String(value);this.children=[];}
 get textContent(){return this._text+this.children.map(node=>node.textContent).join('\n');}
 set innerHTML(value){throw Error('Literal DOM rendering required');}
 appendChild(node){this.children.push(node);return node;}
 replaceChildren(...nodes){this.children=nodes;this._text='';}
 addEventListener(kind,callback){this.listeners[kind]=callback;}
 emit(kind){if(this.listeners[kind])this.listeners[kind]({preventDefault(){}});}
 focus(){document.activeElement=this;} scrollIntoView(){}
 click(){downloads.push({href:this.href,name:this.download});this.emit('click');} remove(){}
}
const ids={};for(const id of input.ids)ids[id]=new Element('section');
ids.source=new Element('select');
const document={getElementById:id=>ids[id]||null,createElement:tag=>new Element(tag),visibilityState:'visible',activeElement:null,body:new Element('body')};
const downloads=[],blobs=new Map(),revoked=[];
const exportURL={createObjectURL(blob){const url='blob:fixture-'+blobs.size;blobs.set(url,blob);return url;},revokeObjectURL(url){revoked.push(url);}};
const lifecycle=input.mode.startsWith('close')||input.mode.startsWith('export')||['retention','capacity_full','capacity_mismatch'].includes(input.mode);
const otherSessionId='mb-'+'3'.repeat(32);
const sourceId='src-'+'a'.repeat(24),sessionId='mb-'+'1'.repeat(32),jobId='job-'+'2'.repeat(32);
let epoch='context-'+'a'.repeat(32),enabled=input.mode!=='readonly',state='idle',activeJob='',jobState='',lastReply='',rounds=[];
let dropSend=['unknown_cancel','retry','digest','cross','sameedit','source','epoch_read','epoch_lookup','pagehide'].includes(input.mode),dropCancel=input.mode==='unknown_cancel',epochErrorPath='';
const receipts=new Map(),hidden=new Set(),requests=[],invocations={create:0,send:0,cancel:0,close:0},listeners={},timers=[];
const cfg=()=>({enabled:true,context:epoch,workspace:'/synthetic/current',source_id:sourceId,
 configuration:{agent:'synthetic',provider:'synthetic',model:'fixture',runtime:'fixture',timeout_seconds:30},
 limits:{sessions:input.mode==='capacity_full'?1:4,requests:128,prompt_bytes:16384,ordinary_request_limit:124},
 ...(lifecycle?{capacity:{active_sessions:created&&state!=='closed'?1:0,session_limit:input.mode.startsWith('capacity_')?1:4,retained_sessions:created?1:0,retained_limit:8,retired_sessions:0}}:{})});
function summary(){return {session_id:sessionId,name:'<script>owned</script>',created_at:'now',managed:true,
 status:state,controllable:state==='idle',active_job_id:activeJob,active_turn_id:'',active_job_state:jobState,
 can_send:state==='idle',can_cancel:!!activeJob&&jobState!=='interrupting',error:'',
 ...(lifecycle?{can_close:state==='idle',last_job_id:invocations.send?jobId:''}:{})};}
function detail(){return exportFixture({...summary(),active_text:activeJob?'literal streaming <img src=x>':'',active_text_is_excerpt:true,
 turns:rounds,events:lifecycle?[{kind:'turn.completed',payload:{state:'completed',token:'payload-secret',context:epoch}}]:[],coverage:{turns_returned:rounds.length,turns_available_in_manager_window:rounds.length,
 events_returned:lifecycle?1:0,events_available_in_manager_window:lifecycle?1:0,history_is_bounded:true,reply_byte_limit:16384}});}
function exportFixture(row){
 if(input.mode==='export_metadata'){
  row.configuration={token:'cfg-secret'};row.context='extra-context-secret';row.request_id='extra-key-secret';
  row.coverage.extra={context:'coverage-secret'};row.turns=row.turns.map(turn=>({...turn,created_at:{secret:'turn-time-secret'},request_id:'turn-key-secret'}));
  row.events[0].payload={state:'completed',status:null,reason:null,exit_code:0,success:false,
   context:'payload-secret',nested:{token:'nested-secret'},array:['array-secret']};
 }
 if(input.mode==='export_scalar_budget')row.events[0].payload.reason='界'.repeat(1366);
 if(input.mode==='export_bad_utf8')row.events[0].payload.reason='\ud800';
 if(input.mode==='export_json_budget'){
  row.events=Array.from({length:20},()=>({kind:'turn.completed',payload:{reason:'\u0000'.repeat(4096)}}));
  row.coverage.events_returned=20;row.coverage.events_available_in_manager_window=20;
 }
 return row;
}
function otherSummary(){return {...summary(),session_id:otherSessionId,name:'other owned session',status:'idle',controllable:true,active_job_id:'',active_turn_id:'',active_job_state:'',can_send:true,can_cancel:false};}
let created=false;
function reply(data,status=200){return new Response(JSON.stringify({data}),{status,headers:{'Content-Type':'application/json'}});}
function failure(status,body){return new Response(JSON.stringify(body),{status,headers:{'Content-Type':'application/json'}});}
function fakeFetch(path,options){
 const record={path,method:options.method||'GET',body:options.body||'',headers:{...options.headers}};requests.push(record);
 assert(!path.includes('token='));assert.equal(record.headers.Authorization,'Bearer fixture-control-token');
 if(path.endsWith('/context'))return Promise.resolve(reply(enabled?cfg():{enabled:false}));
 if(record.headers['X-ABR-Workspace-Context']!==epoch)return Promise.resolve(failure(409,{error:{code:'context_changed'}}));
 if(epochErrorPath&&path.endsWith(epochErrorPath)){epochErrorPath='';epoch='b'.repeat(64);return Promise.resolve(failure(409,{error:{code:'context_changed'}}));}
 if(record.method==='GET'){
  if(path.endsWith('/sessions'))return Promise.resolve(reply(created?(input.mode==='retention'?[summary(),...Array.from({length:7},(_,i)=>({...summary(),session_id:'mb-'+String(i+4).repeat(32),status:'closed',can_send:false,can_close:false}))]:['cross','createlate_b','close_late'].includes(input.mode)?[summary(),otherSummary()]:[summary()]):(input.mode==='createlate_b'?[otherSummary()]:[])));
  if(path.endsWith('/sessions/'+sessionId))return Promise.resolve(reply(detail()));
  if(path.endsWith('/sessions/'+otherSessionId))return Promise.resolve(reply({...detail(),...otherSummary(),turns:[],active_text:''}));
  if(path.endsWith('/requests'))return Promise.resolve(reply([...receipts.values()].reverse().slice(0,20)));
  const key=path.split('/').pop();if(hidden.has(key)||!receipts.has(key))return Promise.resolve(failure(404,{error:'not found'}));
  const value={...receipts.get(key)};if(input.mode==='digest')value.body_sha256='0'.repeat(64);
  return Promise.resolve(reply(value));
 }
 const key=record.headers['Idempotency-Key'],body=JSON.parse(record.body),hash=createHash('sha256').update(record.body).digest('hex');
 assert(/^wc-[a-f0-9]{32}$/.test(key));
 if(receipts.has(key)){const old=receipts.get(key);assert.equal(old.body_sha256,hash);return Promise.resolve(reply(old,old.http_status));}
 const action=path.endsWith('/turn')?'send':path.endsWith('/cancel')?'cancel':path.endsWith('/close')?'close':'create';
 if(action==='close'&&input.mode==='close_rejected')return Promise.resolve(failure(409,{error:{code:'job_conflict',message:'last job changed'},invocation_started:false,context:epoch}));
 if(action==='send'&&(input.mode==='capacity'||input.mode==='terminal_next_rejected'&&invocations.send===1))return Promise.resolve(failure(409,{error:{code:'request_capacity',message:'ordinary capacity exhausted'},invocation_started:false,context:epoch}));
 invocations[action]++;
 let result,status;
 if(action==='create'){created=true;result={session_id:sessionId,managed:true,status:'idle'};status=201;}
 else if(action==='close'){assert.equal(body.expected_last_job_id,invocations.send?jobId:'');state='closing';result={session_id:sessionId,status:'closing'};status=202;}
 else{
  if(action==='send'){assert(body.prompt);state='running';activeJob=invocations.send===1?jobId:'job-'+'4'.repeat(32);jobState='running';}
  else{assert.equal(body.expected_job_id,jobId);jobState='interrupting';}
  result={session_id:sessionId,job_id:activeJob,turn_id:'',state:jobState};status=202;
 }
 const receipt={request_id:key,body_sha256:hash,action,target:action==='create'?'':sessionId,status:'completed',http_status:status,result,error:null};receipts.set(key,receipt);
 if(action==='create'&&input.mode.startsWith('createlate')){hidden.add(key);return Promise.reject(Error('fixture lost creation response'));}
 if(action==='send'&&dropSend){dropSend=false;hidden.add(key);return Promise.reject(Error('fixture lost response'));}
 if(action==='cancel'&&dropCancel){dropCancel=false;hidden.add(key);return Promise.reject(Error('fixture lost cancellation response'));}
 if(action==='close'&&['close_unknown','close_late','close_sameedit'].includes(input.mode)){hidden.add(key);return Promise.reject(Error('fixture lost close response'));}
 return Promise.resolve(reply(receipt,status));
}
const context=vm.createContext({$:id=>ids[id]||null,document,source:ids.source,token:'fixture-control-token',connected:true,authBlocked:false,
 requestVersion:0,pending:null,busy:false,stopPolling(){},clearView(){},noteDenied(){},
 TextEncoder:input.mode==='capability'?undefined:TextEncoder,TextDecoder,Uint8Array,AbortController,
 crypto:webcrypto,performance,fetch:fakeFetch,console,Date,JSON,Error,Promise,Map,Set,Blob:input.mode==='export_capability'?undefined:Blob,URL:exportURL,
 setTimeout(callback){const timer={callback};timers.push(timer);return timer;},clearTimeout(){},
 addEventListener(kind,callback){listeners[kind]=callback;}});
context.window=context;
vm.runInContext('let workspaceControl;'+input.script,context,{timeout:1000});
const evaluate=code=>vm.runInContext(code,context,{timeout:1000});
const wait=()=>new Promise(resolve=>setTimeout(resolve,5));
async function until(predicate){for(let n=0;n<300;n++){if(predicate())return;await wait();}throw Error('fixture did not settle: '+ids['wc-problem'].textContent);}
async function refresh(){evaluate("workspaceControl.host('tasks')");await until(()=>!ids['wc-access'].textContent.includes('正在重新核对')&&!ids['wc-refresh'].disabled);}
function allText(){return Object.values(ids).map(node=>node.textContent).join('\n');}
async function create(){ids['wc-name'].value='new explicit session';assert(!ids['wc-create'].disabled);ids['wc-create-form'].emit('submit');await until(()=>invocations.create===1&&!ids['wc-send'].disabled);assert.equal(ids['wc-session'].value,sessionId);}
async function send(prompt){ids['wc-prompt'].value=prompt;ids['wc-prompt'].emit('input');ids['wc-send-form'].emit('submit');await until(()=>invocations.send===1&&!ids['wc-confirm-cancel'].disabled);}
async function exportCase(){
  rounds=[{job_id:jobId,turn_id:'recorded-turn',status:'completed',prompt:'bounded prompt',prompt_is_excerpt:true,
   text:'retained literal <script>reply</script>',text_truncated:true,reason:''}];
  if(input.mode==='export_json_budget')rounds=Array.from({length:10},(_,i)=>({...rounds[0],job_id:'job-'+String(i).repeat(32),text:'\u0000'.repeat(16384),prompt:'\u0000'.repeat(2048)}));
  await refresh();await until(()=>!ids['wc-download'].disabled);
  ids['wc-prompt'].value='private unsent draft';ids['wc-prompt'].emit('input');
  if(['export_scalar_budget','export_bad_utf8','export_json_budget'].includes(input.mode))return rejectedExport();
  const before=requests.length;ids['wc-download'].emit('click');assert.equal(downloads.length,1);assert.equal(requests.length,before);
  const raw=await blobs.get(downloads[0].href).text(),saved=JSON.parse(raw);
  assert.equal(saved.session.session_id,sessionId);assert.equal(saved.turns[0].text,rounds[0].text);assert.equal(saved.turns[0].text_truncated,true);
  assert.equal(saved.coverage.history_is_bounded,true);assert.equal(saved.verification.goal_acceptance,'not_verified');assert(saved.observed_at);
  assert.equal(saved.coverage.events_are_projection,true);
  for(const secret of ['fixture-control-token',epoch,'private unsent draft','payload-secret','body_sha256','request_id'])assert(!raw.includes(secret),secret);
  if(input.mode==='export_metadata'){
   for(const secret of ['cfg-secret','extra-context-secret','extra-key-secret','coverage-secret','turn-time-secret','turn-key-secret','nested-secret','array-secret'])assert(!raw.includes(secret),secret);
   assert.equal(saved.events[0].payload.exit_code,0);assert.equal(saved.events[0].payload.success,false);assert.equal(saved.events[0].payload.reason,null);assert.equal(saved.events[0].payload.status,null);
  }
  assert.equal(downloads[0].name,'abr-session-'+sessionId+'.json');assert.equal(invocations.send,0);
  if(input.mode==='export_epoch'){epoch='context-'+'b'.repeat(32);evaluate("workspaceControl.host('tasks')");await until(()=>ids['wc-download'].disabled);}
  else if(input.mode==='export_source'){ids.source.value='src-'+'b'.repeat(24);evaluate("workspaceControl.host('scope')");assert(ids['wc-download'].disabled);ids['wc-download'].emit('click');assert.equal(downloads.length,1);}
  else listeners.pagehide();assert(revoked.includes(downloads[0].href));return;
}
async function rejectedExport(){
 const before=requests.length,visible=ids['wc-current'].textContent;
 if(input.mode==='export_scalar_budget')assert(Buffer.byteLength(detail().events[0].payload.reason,'utf8')>4096);
 if(input.mode==='export_json_budget'){
  for(const turn of rounds){assert(Buffer.byteLength(turn.text,'utf8')<=16384);assert(Buffer.byteLength(turn.prompt,'utf8')<=2048);}
  for(const event of detail().events)assert(Buffer.byteLength(event.payload.reason,'utf8')<=4096);
 }
 ids['wc-download'].emit('click');assert.equal(downloads.length,0);assert.equal(blobs.size,0);assert.equal(requests.length,before);
 assert.equal(ids['wc-prompt'].value,'private unsent draft');assert.equal(ids['wc-current'].textContent,visible);assert(!ids['wc-send'].disabled);
 assert(ids['wc-problem'].textContent.includes(input.mode==='export_json_budget'?'1048576':'服务文本编码或字节上限无效'));
}
async function settleClose(){
 await until(()=>invocations.close===1&&ids['wc-close'].disabled);assert(!ids['wc-confirm-close'].checked);
 if(['close_unknown','close_late','close_sameedit'].includes(input.mode)){
  await until(()=>!ids['wc-lookup'].disabled);assert.equal(ids['wc-prompt'].value,'unsent close draft');
  assert(ids['wc-create'].disabled);assert(ids['wc-retry'].disabled);assert(ids['wc-retained-body'].textContent.includes('expected_last_job_id'));
  if(input.mode==='close_late'){
   ids['wc-session'].value=otherSessionId;ids['wc-session'].emit('change');await until(()=>ids['wc-current'].textContent.includes('other owned session'));
   ids['wc-prompt'].value='unsent close draft';ids['wc-prompt'].emit('input');
   hidden.clear();ids['wc-lookup'].emit('click');await until(()=>ids['wc-reconcile'].hidden);
   assert.equal(ids['wc-session'].value,otherSessionId);assert.equal(ids['wc-prompt'].value,'unsent close draft');assert.equal(invocations.close,1);return;
  }
  if(input.mode==='close_sameedit'){
   ids['wc-prompt'].value='newer draft';ids['wc-prompt'].emit('input');ids['wc-prompt'].value='unsent close draft';ids['wc-prompt'].emit('input');
   hidden.clear();ids['wc-lookup'].emit('click');await until(()=>ids['wc-reconcile'].hidden);assert.equal(ids['wc-prompt'].value,'unsent close draft');return;
  }
  hidden.clear();ids['wc-lookup'].emit('click');await until(()=>ids['wc-reconcile'].hidden);
 }
 await until(()=>ids['wc-feedback'].textContent.includes('等待确认关闭'));
 assert.equal(invocations.close,1);assert.equal(ids['wc-prompt'].value,'');assert(ids['wc-close'].disabled);
 if(input.mode==='close_cleanup_unknown'){
  state='close_unknown';await refresh();assert(ids['wc-close'].disabled);assert(ids['wc-close-target'].textContent.includes('仍保留活动名额'));
  assert(ids['wc-capacity'].textContent.includes('1 / 4'));assert(!ids['wc-download'].disabled);
  assert(ids['wc-feedback'].textContent.includes('关闭结果未知'));assert(!ids['wc-feedback'].textContent.includes('等待确认关闭'));return;
 }
 state='closed';await refresh();await until(()=>ids['wc-current'].textContent.includes('已关闭'));
 assert(ids['wc-close'].disabled);assert(ids['wc-send'].disabled);assert(ids['wc-capacity'].textContent.includes('0 / 4'));
 assert(ids['wc-feedback'].textContent.includes('已确认关闭'));assert(!ids['wc-feedback'].textContent.includes('等待确认关闭'));return;
}
async function closeCase(){
 assert(!ids['wc-confirm-close'].disabled);assert(ids['wc-close'].disabled);
 ids['wc-prompt'].value='unsent close draft';ids['wc-prompt'].emit('input');
 ids['wc-confirm-close'].checked=true;ids['wc-confirm-close'].emit('change');assert(ids['wc-close'].disabled);
 if(input.mode==='close_stale'){
  ids['wc-discard-draft'].checked=true;ids['wc-discard-draft'].emit('change');assert(!ids['wc-close'].disabled);
  invocations.send=1;await refresh();await until(()=>ids['wc-close'].disabled);assert(!ids['wc-confirm-close'].checked);assert.equal(invocations.close,0);return;
 }
 ids['wc-discard-draft'].checked=true;ids['wc-discard-draft'].emit('change');assert(!ids['wc-close'].disabled);
 if(input.mode==='close_draft_change'){
  ids['wc-prompt'].value='newer private draft';ids['wc-prompt'].emit('input');assert(ids['wc-close'].disabled);
  assert(!ids['wc-confirm-close'].checked);assert(!ids['wc-discard-draft'].checked);assert.equal(invocations.close,0);return;
 }
 ids['wc-close'].emit('click');
 if(input.mode==='close_rejected'){
  await until(()=>ids['wc-feedback'].textContent.includes('请求未进入执行'));assert.equal(invocations.close,0);
  assert.equal(ids['wc-prompt'].value,'unsent close draft');assert(ids['wc-reconcile'].hidden);return;
 }
 return settleClose();
}
async function lifecycleCase(){
 assert(ids['wc-confirm-close'],'idle close confirmation is missing');assert(ids['wc-download'],'bounded export control is missing');
 if(input.mode==='retention'){assert.equal(ids['wc-session'].children.length,9);assert(ids['wc-capacity'].textContent.includes('保留'));return;}
 if(input.mode==='capacity_full'){assert(ids['wc-create'].disabled);assert(ids['wc-capacity'].textContent.includes('名额已满'));assert(!ids['wc-confirm-close'].disabled);return;}
 if(input.mode==='export_capability'){assert(ids['wc-download'].disabled);assert(!ids['wc-send'].disabled);return;}
 if(input.mode.startsWith('export'))return exportCase();
 return closeCase();
}
async function main(){
 if(input.mode==='capability'){assert(allText().includes('浏览器缺少安全管理能力'));assert.equal(requests.length,0);return;}
 evaluate("workspaceControl.host('tasks')");
 if(input.mode==='readonly'){await until(()=>ids['wc-access'].textContent.includes('仅查看'));assert(ids['wc-enabled'].hidden);assert.equal(invocations.create,0);return;}
 if(input.mode==='capacity_mismatch'){await until(()=>ids['wc-problem'].textContent.includes('容量上限与固定配置不一致'));assert(ids['wc-create'].disabled);assert.equal(invocations.create,0);return;}
 await until(()=>!ids['wc-create'].disabled);
 if(input.mode==='createlate_b'){
  ids['wc-session'].value=otherSessionId;ids['wc-session'].emit('change');await until(()=>!ids['wc-send'].disabled);
  ids['wc-prompt'].value='draft for B';ids['wc-prompt'].emit('input');
  ids['wc-name'].value='new A';ids['wc-create-form'].emit('submit');
  await until(()=>!ids['wc-lookup'].disabled&&ids['wc-session'].children.some(row=>row.value===sessionId));
  hidden.clear();ids['wc-lookup'].emit('click');await until(()=>ids['wc-reconcile'].hidden&&!ids['wc-send'].disabled);
  assert.equal(ids['wc-session'].value,otherSessionId);assert.equal(ids['wc-prompt'].value,'draft for B');
  assert(ids['wc-current'].textContent.includes(otherSessionId));assert(ids['wc-feedback'].textContent.includes('保留当前查看与草稿'));
  ids['wc-session'].value=sessionId;ids['wc-session'].emit('change');await until(()=>ids['wc-current'].textContent.includes(sessionId));
  assert.equal(ids['wc-prompt'].value,'');return;
 }
 if(input.mode==='createlate'){
  ids['wc-name'].value='new creation';ids['wc-create-form'].emit('submit');
  await until(()=>!ids['wc-reconcile'].hidden&&!ids['wc-lookup'].disabled);
  assert.equal(ids['wc-session'].value,'');assert(ids['wc-session'].children.some(row=>row.value===sessionId));
  hidden.clear();ids['wc-lookup'].emit('click');await until(()=>!ids['wc-send'].disabled);
  assert.equal(ids['wc-session'].value,sessionId);assert(ids['wc-current'].textContent.includes(sessionId));
  await send('bound new selection');assert.equal(invocations.send,1);return;
 }
 await create();
 if(lifecycle)return lifecycleCase();
 if(input.mode==='idle_notice'){
  assert(!ids['wc-current'].textContent.includes('取消请求已提交'));
  assert(ids['wc-confirm-close'].disabled);assert(ids['wc-capacity'].textContent.includes('未知'));
  assert.equal(invocations.send,0);assert.equal(invocations.cancel,0);return;
 }
 if(input.mode==='draft'){
  ids['wc-prompt'].value='my unsent instruction';
  assert(evaluate("workspaceControl.draft({source_id:'"+sourceId+"',title:'literal <script>summary</script>'})"));
  assert.equal(ids['wc-prompt'].value,'my unsent instruction\n\nliteral <script>summary</script>');
  const full='界'.repeat(5461);ids['wc-prompt'].value=full;
  assert.equal(evaluate("workspaceControl.draft({source_id:'"+sourceId+"',title:'more'})"),false);
  assert.equal(ids['wc-prompt'].value,full);assert.equal(invocations.send,0);return;
 }
 if(input.mode==='budget'){
  for(const value of ['界'.repeat(6000),'\u0000'.repeat(4000)]){
   ids['wc-prompt'].value=value;ids['wc-send-form'].emit('submit');await wait();assert.equal(invocations.send,0);assert.equal(ids['wc-prompt'].value,value);
   assert(!ids['wc-reconcile'].hidden===false);assert(ids['wc-problem'].textContent.includes('字节'));
  }return;
 }
 if(input.mode==='capacity'){
  ids['wc-prompt'].value='capacity intent';ids['wc-send-form'].emit('submit');await until(()=>requests.some(row=>row.path.endsWith('/turn'))&&!ids['wc-send'].disabled);
  assert.equal(invocations.send,0);assert(ids['wc-reconcile'].hidden);assert.equal(ids['wc-prompt'].value,'capacity intent');return;
 }
 const prompt='original private intent <script>must stay text</script>';
 await send(prompt);
 assert(allText().includes('literal streaming <img src=x>'));
 if(input.mode.startsWith('terminal_')){
  const suffix=input.mode.slice(9),status=['completed','cancelled','failed','unknown'].includes(suffix)?suffix:'completed';
  const reply=input.mode==='terminal_empty'?'':'final literal <script>no execution</script>';
  state='idle';activeJob='';jobState='';rounds=[{job_id:jobId,turn_id:'recorded-turn',status,
   prompt:'bounded prompt',prompt_is_excerpt:true,text:reply,text_truncated:input.mode==='terminal_truncated',reason:''}];
  await refresh();await until(()=>ids['wc-current'].textContent.includes('最近已记录轮次'));
  assert(ids['wc-current'].textContent.includes(reply||'本轮未记录回复正文'));
  assert(ids['wc-current'].textContent.includes(jobId));
  if(input.mode==='terminal_truncated')assert(ids['wc-current'].textContent.includes('回复片段已截断'));
  assert(!ids['wc-feedback'].textContent.includes('等待执行结果'));
  assert(!ids['wc-current'].textContent.includes('取消请求已提交'));
  if(input.mode==='terminal_next_unknown'||input.mode==='terminal_next_rejected'){
   dropSend=true;ids['wc-prompt'].value='new B intent';ids['wc-prompt'].emit('input');ids['wc-send-form'].emit('submit');
   if(input.mode==='terminal_next_unknown'){
    await until(()=>!ids['wc-reconcile'].hidden&&!ids['wc-lookup'].disabled);
    assert.equal(invocations.send,2);assert.equal(activeJob,'job-'+'4'.repeat(32));
    assert(!ids['wc-feedback'].textContent.includes('已记录完成'));
   }else{
    await until(()=>ids['wc-feedback'].textContent.includes('请求未进入执行'));
    assert.equal(invocations.send,1);assert(ids['wc-reconcile'].hidden);
   }
   assert.equal(ids['wc-prompt'].value,'new B intent');
  }return;
 }
 if(input.mode==='lifecycle'){
  ids['wc-confirm-cancel'].checked=true;ids['wc-confirm-cancel'].emit('change');assert(!ids['wc-cancel'].disabled);ids['wc-cancel'].emit('click');
  await until(()=>invocations.cancel===1&&ids['wc-cancel'].disabled);assert(!ids['wc-confirm-cancel'].checked);assert(allText().includes('等待执行者终态'));return;
 }
 await until(()=>!ids['wc-reconcile'].hidden&&!ids['wc-lookup'].disabled);
 assert(ids['wc-create'].disabled);assert(ids['wc-send'].disabled);assert(ids['wc-retained-body'].textContent.includes(prompt));
 if(input.mode==='pagehide'){
  listeners.pagehide();assert.equal(ids['wc-retained-body'].textContent,'');assert.equal(ids['wc-prompt'].value,'');
  assert.equal(context.token,'');assert.equal(context.connected,false);assert.equal(context.authBlocked,true);
  const before=requests.length;evaluate("workspaceControl.host('tasks')");await wait();assert.equal(requests.length,before);return;
 }
 if(input.mode==='sameedit'){
  ids['wc-prompt'].value='new draft';ids['wc-prompt'].emit('input');ids['wc-prompt'].value=prompt;ids['wc-prompt'].emit('input');
  hidden.clear();ids['wc-lookup'].emit('click');await until(()=>ids['wc-reconcile'].hidden);
  assert.equal(ids['wc-prompt'].value,prompt);return;
 }
 if(input.mode==='epoch_read'||input.mode==='epoch_lookup'){
  epochErrorPath=input.mode==='epoch_read'?'/sessions':'/requests/'+[...receipts.keys()].at(-1);
  if(input.mode==='epoch_read')evaluate("workspaceControl.host('tasks')");else ids['wc-lookup'].emit('click');
  await until(()=>ids['wc-retained-body'].textContent==='');
  assert.equal(ids['wc-prompt'].value,'');assert(ids['wc-caption'].textContent.includes('未确认'));return;
 }
 if(input.mode==='retry'){
  const before=requests.filter(row=>row.path.endsWith('/turn'))[0];ids['wc-retry'].emit('click');await until(()=>ids['wc-reconcile'].hidden);
  const repeated=requests.filter(row=>row.path.endsWith('/turn'));assert.equal(repeated.length,2);assert.equal(invocations.send,1);
  assert.equal(repeated[1].body,before.body);assert.equal(repeated[1].headers['Idempotency-Key'],before.headers['Idempotency-Key']);return;
 }
 if(input.mode==='cross'){
  ids['wc-session'].value=otherSessionId;ids['wc-session'].emit('change');await until(()=>ids['wc-current'].textContent.includes('other owned session'));
  ids['wc-prompt'].value=prompt;hidden.clear();ids['wc-lookup'].emit('click');await until(()=>ids['wc-reconcile'].hidden);
  assert.equal(ids['wc-session'].value,otherSessionId);assert.equal(ids['wc-prompt'].value,prompt);return;
 }
 if(input.mode==='digest'){
  hidden.clear();ids['wc-lookup'].emit('click');await until(()=>ids['wc-problem'].textContent.includes('摘要'));
  assert(!ids['wc-reconcile'].hidden);assert(ids['wc-create'].disabled);
  epoch='context-'+'b'.repeat(32);evaluate("workspaceControl.host('tasks')");await until(()=>ids['wc-retained-body'].textContent==='');
  assert.equal(ids['wc-prompt'].value,'');assert(ids['wc-caption'].textContent.includes('未确认'));return;
 }
 if(input.mode==='source'){
  ids.source.value='src-'+'b'.repeat(24);evaluate("workspaceControl.host('scope')");await wait();assert.equal(ids['wc-prompt'].value,'');
  assert.equal(ids['wc-retained-body'].textContent,'');assert(ids['wc-retry'].disabled);
  ids.source.value=sourceId;evaluate("workspaceControl.host('scope')");await until(()=>!ids['wc-retry'].disabled);assert(ids['wc-retained-body'].textContent.includes(prompt));return;
 }
 assert.equal(input.mode,'unknown_cancel');
 ids['wc-confirm-cancel'].checked=true;ids['wc-confirm-cancel'].emit('change');assert(!ids['wc-cancel'].disabled);ids['wc-cancel'].emit('click');
 await until(()=>invocations.cancel===1&&!ids['wc-cancel-reconcile'].hidden&&!ids['wc-cancel-lookup'].disabled);
 assert(!ids['wc-reconcile'].hidden);assert(ids['wc-send'].disabled);assert(ids['wc-cancel'].disabled);
 hidden.clear();ids['wc-cancel-lookup'].emit('click');await until(()=>ids['wc-cancel-reconcile'].hidden);
 ids['wc-lookup'].emit('click');await until(()=>ids['wc-reconcile'].hidden);
 assert.equal(invocations.send,1);assert.equal(invocations.cancel,1);
 assert.equal(requests.filter(row=>row.method==='POST').length,3);
}
main().then(()=>console.log(JSON.stringify({result:'passed',mode:input.mode,posts:requests.filter(row=>row.method==='POST').length,
 invocations,token_in_urls:requests.some(row=>row.path.includes('fixture-control-token'))}))).catch(error=>{console.error(error.stack);process.exitCode=1;});
