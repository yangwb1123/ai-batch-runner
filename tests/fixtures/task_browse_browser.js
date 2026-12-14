'use strict';
// Explicit DOM/HTTP model: not real Chrome, server or provider acceptance.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
class Element{
 constructor(tag){this.tagName=tag;this.children=[];this.listeners={};this.value='';this.hidden=false;this.disabled=false;this._text='';}
 set textContent(value){this._text=String(value);this.children=[];}get textContent(){return this._text+this.children.map(row=>row.textContent).join('\n');}
 set innerHTML(value){throw Error('Literal rendering required');}
 appendChild(node){this.children.push(node);return node;}replaceChildren(...nodes){this.children=nodes;this._text='';}
 addEventListener(kind,callback){this.listeners[kind]=callback;}emit(kind){this.listeners[kind]?.({preventDefault(){}});}
 focus(){}scrollIntoView(){}
}
const common=['source','tasks','goals','intents','repairs','resources','feedback','attention','attention-summary','activity','detail',
 'intent-detail','task-summary','summary','error','refresh','connection','token-form','token-input','connect','task-count',
 'mobile-tasks','mobile-warnings','mobile-warning-details','mobile-warning-summary','mobile-tasks-view','mobile-tasks-heading','mobile-note'];
const ids={};for(const id of [...common,...input.ids])ids[id]=new Element(id==='source'?'select':'section');
const events={},requests=[],intervals=[],timers=[];
const context=vm.createContext({document:{getElementById:id=>ids[id]||null,createElement:tag=>new Element(tag),
 addEventListener(kind,callback){events[kind]=callback;},visibilityState:'visible'},
 location:{search:'?token=fixture-token',href:'http://127.0.0.1/',pathname:'/',hash:''},history:{replaceState(){}},
 URL,URLSearchParams,AbortController,TextEncoder,TextDecoder,Uint8Array,Date,Promise,Error,JSON,String,Number,Set,Object,Math,
 Option:function(label,value){const row=new Element('option');row.textContent=label;row.value=value;return row;},
 fetch:(path,options)=>new Promise((resolve,reject)=>{requests.push({path,options,resolve,reject});}),
 setInterval(callback){intervals.push(callback);return intervals.length;},clearInterval(){},
 setTimeout(callback){timers.push(callback);return timers.length;},clearTimeout(){},
 addEventListener(kind,callback){events[kind]=callback;},console});
context.window=context;
vm.runInContext(input.scripts[0],context,{timeout:1000});vm.runInContext(input.scripts[1],context,{timeout:1000});
const evaluate=code=>vm.runInContext(code,context,{timeout:1000});
const tick=()=>new Promise(resolve=>setImmediate(resolve));async function settle(){await tick();await tick();await tick();}
function resources(){return {usage:{total_tokens:null,token_coverage:'unavailable',calls:null},billing:{currency_totals:[],
 financial_coverage:'unavailable',unknown_currency_observations:0,missing_amount_observations:0,
 provider_requests:{observed_total:null},assistant_usage_messages:{observed_total:null}}};}
const sourceId='src-'+'a'.repeat(24),otherSource='src-'+'b'.repeat(24),revision='tw-'+'1'.repeat(64);
function task(index,title){return {task_id:'tc-'+index.toString(16).padStart(32,'0'),source_id:sourceId,project:'fixture project',kind:'agent',
 title:title||'Task '+index,status:index%2?'running':'failed',phase:'execution',local_task_id:'local-'+index,run_id:'run-'+index,
 analysis:{flags:[]},flow:{last_observed_stage:null,next_stage:null,next_status:'untracked'},
 time:{elapsed_wall_seconds:null,remaining_seconds:null},forecast:{duration_range_seconds:null},llm:[],goal_links:[],
 delivery:{present_files:null,declared_files:null},...resources()};}
function view(index,overrides={}){
 const params=new URL(requests[index].path,'http://fixture').searchParams,offset=Number(params.get('offset')||0),limit=Number(params.get('limit')||50);
 const observed=125,matched=params.get('q')?'0':125,returned=Math.min(limit,Math.max(0,matched-offset));
 const tasks=Array.from({length:returned},(_,number)=>task(offset+number+1));
 return {schema_version:1,window_only:true,generated_at:'fixture-now',sources:[{source_id:sourceId,name:'fixture project',coverage:[]}],
 tasks,goals:[],intents:[],repairs:[],resources:[],feedback:[],diagnostics:[],activity:{processes:[],diagnostics:[]},
 observed_task_count:observed,omitted_tasks:observed-returned,browse:{search:params.get('q')||'',status:params.get('status')||'',
 order:params.get('order')||'newest',limit,offset,matched_count:Number(matched),returned_count:returned,
 request_search:params.get('q')||'',request_status:params.get('status')||'',has_next:offset+returned<matched,has_previous:offset>0,next_offset:offset+returned<matched?offset+limit:null,
 previous_offset:offset>0?Math.max(0,offset-limit):null,window_revision:revision,
 statuses:[{value:'running',count:63},{value:'failed',count:62}],statuses_truncated:false,window_only:true},...overrides};
}
async function respond(index,value=view(index),status=200){requests[index].resolve(new Response(JSON.stringify(value),{status,headers:{'Content-Type':'application/json'}}));await settle();}
async function apply(q=''){ids['task-browser-query'].value=q;ids['task-browser-query'].emit('input');ids['task-browser-form'].emit('submit');await settle();}
function bothContain(value){assert(ids.tasks.textContent.includes(value));assert(ids['mobile-tasks'].textContent.includes(value));}
async function main(){
 assert.equal(requests.length,1);assert.equal(requests[0].path,'/api/task-browser?limit=50&offset=0&order=newest');
 await respond(0);assert.equal(ids.tasks.children.length,50);assert.equal(ids['mobile-tasks'].children.length,50);
 assert(ids['task-browser-position'].textContent.includes('窗口观察 125，未返回 75'));assert(ids['mobile-warning-summary'].textContent.includes('25 项需关注'));assert.equal(ids['mobile-warnings'].textContent.match(/Task /g).length,25);assert(!ids['task-browser-next'].disabled);
 if(input.mode==='pages'){
  ids['task-browser-next'].emit('click');await settle();assert(requests[1].options.signal.aborted===false);
  assert.equal(ids.tasks.children.length,0);assert.equal(ids['mobile-tasks'].children.length,0);assert(ids['mobile-warning-details'].hidden);
  assert.equal(new URL(requests[1].path,'http://x').searchParams.get('revision'),revision);await respond(1);
  bothContain('Task 51');assert(!ids['task-browser-previous'].disabled);
  evaluate('refresh(true)');await settle();assert.equal(requests[2].path,requests[1].path);await respond(2);
  ids['task-browser-previous'].emit('click');await settle();assert(!requests[3].path.includes('revision='));await respond(3);bothContain('Task 1');return;
 }
 if(input.mode==='query'){
  ids['task-browser-query'].value='unapplied';ids['task-browser-query'].emit('input');evaluate('refresh(true)');await settle();
  assert(!requests[1].path.includes('q='));await respond(1);assert.equal(ids['task-browser-query'].value,'unapplied');
  assert(ids['task-browser-applied'].textContent.includes('草稿尚未应用'));
  ids['task-browser-status'].value='failed';ids['task-browser-order'].value='oldest';ids['task-browser-limit'].value='25';
  await apply('literal <script>search</script>');const params=new URL(requests[2].path,'http://x').searchParams;
  assert.equal(params.get('q'),'literal <script>search</script>');assert.equal(params.get('status'),'failed');assert.equal(params.get('limit'),'25');
  await respond(2);assert.equal(ids.tasks.children.length,0);assert(!ids['task-browser-empty'].hidden);
  ids['task-browser-empty-reset'].emit('click');await settle();assert.equal(requests[3].path,requests[0].path);await respond(3);return;
 }
 if(input.mode==='revision'){
  ids['task-browser-next'].emit('click');await settle();await respond(1,{error:'window changed',code:'window_changed'},409);
  assert(requests.length===3);assert(!requests[2].path.includes('revision='));assert.equal(ids.tasks.children.length,0);
  assert(ids['task-browser-notice'].textContent.includes('已回到首页'));await respond(2);bothContain('Task 1');return;
 }
 if(input.mode==='late'){
  await apply('old intent');await apply('new intent');assert(requests[1].options.signal.aborted);
  const newest=view(2,{tasks:[task(1,'NEW literal <img src=x>')]});Object.assign(newest.browse,{matched_count:1,returned_count:1,has_next:false,next_offset:null});newest.omitted_tasks=124;
  await respond(2,newest);bothContain('NEW literal <img src=x>');await respond(1);bothContain('NEW literal <img src=x>');return;
 }
 if(input.mode==='source'){
  await apply('private query');ids.source.value=otherSource;ids.source.emit('change');await settle();
  assert(requests[1].options.signal.aborted);assert.equal(new URL(requests[2].path,'http://x').searchParams.get('source'),otherSource);
  await respond(2,{error:'source no longer admitted',code:'source_not_found'},404);assert.equal(ids.tasks.children.length,0);
  await respond(1);assert.equal(ids.tasks.children.length,0);assert(ids.error.textContent.includes('source no longer admitted'));return;
 }
 if(input.mode==='auth'){
  await apply('private query');await respond(1,{error:'unauthorized'},401);
  assert.equal(ids['task-browser-query'].value,'');assert.equal(ids.tasks.children.length,0);assert(ids['task-browser-next'].disabled);
  assert.equal(evaluate('token'),'');assert.equal(evaluate('authBlocked'),true);return;
 }
 if(input.mode==='pagehide'){
  ids['task-browser-query'].value='private query';events.pagehide();assert.equal(ids.tasks.children.length,0);
  assert.equal(evaluate('token'),'');return;
 }
 if(input.mode==='pagehide_pending'){
  await apply('private query');events.pagehide();await respond(1);assert.equal(ids['task-browser-query'].value,'');
  assert.equal(ids.tasks.children.length,0);assert(ids['task-browser-next'].disabled);return;
 }
 if(input.mode==='echo'){
  await apply('expected original');const value=view(1);value.browse.request_search='different original';await respond(1,value);
  assert.equal(ids.tasks.children.length,0);assert(ids.error.textContent.includes('原请求不匹配'));return;
 }
 if(input.mode==='budget'){
  evaluate('refresh(true)');await settle();requests[1].resolve(new Response('{'+ ' '.repeat(5*1024*1024)+'}',{headers:{'Content-Type':'application/json'}}));
  await settle();assert.equal(ids.tasks.children.length,0);assert(ids.error.textContent.includes('5 MiB'));return;
 }
 if(input.mode==='malformed'){
  evaluate('refresh(true)');await settle();const value=view(1);value.browse.returned_count=49;await respond(1,value);
  assert.equal(ids.tasks.children.length,0);assert.equal(ids['mobile-tasks'].children.length,0);assert(ids.error.textContent.includes('契约冲突'));return;
 }
 if(input.mode==='bytes'){
  const before=requests.length;await apply('界'.repeat(100));assert.equal(requests.length,before);
  assert(ids['task-browser-notice'].textContent.includes('256 UTF-8 字节'));assert.equal(ids.tasks.children.length,50);return;
 }
 if(input.mode==='controller'){
  evaluate("globalThis.privateInstruction='must keep';workspaceControl={host:kind=>{if(kind==='scope'||kind==='credential')globalThis.privateInstruction='cleared';},draft:()=>false,draftButton:()=>{}};");
  await apply('new query');assert.equal(evaluate('privateInstruction'),'must keep');return;
 }
 throw Error('unknown fixture mode '+input.mode);
}
main().then(()=>console.log(JSON.stringify({result:'passed',mode:input.mode,requests:requests.map(row=>({path:row.path,
 method:row.options.method||'GET',authorization:row.options.headers.Authorization||''}))}))).catch(error=>{console.error(error.stack);process.exitCode=1;});
