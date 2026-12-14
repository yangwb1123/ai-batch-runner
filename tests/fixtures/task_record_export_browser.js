'use strict';
// Delivered-script state model: assertions below do not claim real-browser evidence.
const assert=require('node:assert/strict'),vm=require('node:vm');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const requests=[],timers=[],intervals=[],downloads=[],created=[],revoked=[],windowEvents={},documentEvents={};
const token='fixture-task-export-token';let now=1000,document;
class Element{
 constructor(tag){this.tagName=tag;this.children=[];this.listeners={};this.value='';this.disabled=false;this.hidden=false;this.open=false;this._text='';}
 set textContent(value){this._text=String(value);this.children=[];}
 get textContent(){return this._text+this.children.map(child=>child.textContent).join('\n');}
 set innerHTML(value){throw Error('HTML assignment is forbidden');}
 appendChild(child){this.children.push(child);child.parent=this;return child;}
 replaceChildren(...children){this._text='';this.children=children;}
 addEventListener(kind,callback){(this.listeners[kind]??=[]).push(callback);}
 emit(kind){for(const callback of this.listeners[kind]||[])callback({preventDefault(){},target:this});}
 click(){if(this.tagName==='a'&&input.mode==='anchor_error')throw Error('synthetic anchor click failed');if(this.tagName==='a')downloads.push({name:this.download,url:this.href,blob:created.find(row=>row.url===this.href)?.blob});else if(!this.disabled)this.emit('click');}
 remove(){if(this.parent)this.parent.children=this.parent.children.filter(child=>child!==this);}
 descendants(tag){return this.children.flatMap(child=>[...(child.tagName===tag?[child]:[]),...child.descendants(tag)]);}
 focus(){document.activeElement=this;}
 scrollIntoView(){}
}
const ids={};for(const name of input.ids){if(input.mode==='legacy'&&['task-record-export','task-record-download','task-record-export-note'].includes(name))continue;ids[name]=new Element(name==='source'?'select':'section');ids[name].id=name;}
for(const name of ['intent-detail','task-summary','task-record-export'])if(ids[name])ids[name].hidden=true;
if(ids['task-record-download'])ids['task-record-download'].disabled=true;
document={getElementById:name=>ids[name]||null,createElement:tag=>new Element(tag),body:new Element('body'),
 visibilityState:'visible',activeElement:null,addEventListener(kind,callback){(documentEvents[kind]??=[]).push(callback);}};
function MockURL(...args){return new URL(...args);}
MockURL.createObjectURL=blob=>{const url='blob:task-export-'+(created.length+1);created.push({url,blob});return url;};
MockURL.revokeObjectURL=url=>revoked.push(url);
const context=vm.createContext({document,location:{search:'?token='+token,href:'http://127.0.0.1/?token='+token},
 URL:MockURL,URLSearchParams,TextEncoder,TextDecoder,Uint8Array,Blob,AbortController,performance:{now:()=>now},
 Option:function(text,value){const node=new Element('option');node.textContent=text;node.value=value;return node;},
 fetch:(path,options)=>new Promise((resolve,reject)=>requests.push({path,options,resolve,reject})),
 setInterval:(callback,delay)=>{intervals.push({callback,delay});return intervals.length;},clearInterval(){},
 setTimeout:(callback,delay)=>{const timer={callback,delay,cleared:false};timers.push(timer);return timer;},
 clearTimeout(timer){if(timer)timer.cleared=true;},
 addEventListener(kind,callback){(windowEvents[kind]??=[]).push(callback);}});
context.window=context;
vm.runInContext(input.script,context,{timeout:1000});
const evaluate=code=>vm.runInContext(code,context,{timeout:1000});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function response(view,marker=''){
 let raw=JSON.stringify(view);if(marker==='nonfinite')raw=raw.replace('"__NONFINITE__"','1e999');
 const bytes=new TextEncoder().encode(raw);let done=false;
 return {ok:true,status:200,headers:{get:()=> 'application/json'},body:{getReader:()=>({
   read:async()=>done?{done:true}:(done=true,{done:false,value:bytes}),cancel:async()=>{},releaseLock(){}})},json:async()=>view};
}
async function respond(index,view,marker){requests[index].resolve(response(view,marker));await tick();await tick();}
function clickTask(){ids.tasks.descendants('button')[0].emit('click');}
function download(){assert(ids['task-record-download'],'export button is missing');ids['task-record-download'].emit('click');}
async function latest(){assert(downloads.length,'No browser-local download was initiated');const item=downloads.at(-1);assert(item.blob);return JSON.parse(await item.blob.text());}
function noDownload(count){download();assert.equal(downloads.length,count);}
function flatten(value){return JSON.stringify(value);}
function addEvent(kind,where=windowEvents){for(const callback of where[kind]||[])callback({preventDefault(){}});}
async function main(){
 assert.equal(requests.length,1);const first=input.views[0];
 first.tasks[0].opaque_unknown='DO-NOT-EXPORT-UNKNOWN';first.tasks[0].artifacts=[{path:'DO-NOT-EXPORT-PATH'}];
 first.tasks[0].plan={command:'DO-NOT-EXPORT-PLAN'};first.unknown_query='DO-NOT-EXPORT-QUERY';
 first.tasks[0].cost_detail={value:'DO-NOT-EXPORT-COST'};
 first.tasks[0].goal_links=[{goal_id:'declared-goal',acceptance:'operator_attested',statement:'DO-NOT-EXPORT-GOAL-STATEMENT'}];
 if(input.mode==='nonfinite')first.tasks[0].time.elapsed_wall_seconds='__NONFINITE__';
 if(input.mode==='unicode')first.tasks[0].title='\ud800';
 if(input.mode==='credential_echo')first.tasks[0].title='recorded '+token;
 if(input.mode==='array_row')first.tasks[0]=[];
 await respond(0,first,input.mode);
 if(input.mode==='array_row'){noDownload(0);assert.equal(created.length,0);return;}
 clickTask();
 if(input.mode==='legacy'){
  assert(!ids['task-record-export']);assert(!ids['task-summary'].hidden);
  evaluate('refresh(true)');await respond(1,input.views[1]);
  assert(ids['task-summary'].textContent.includes('EXPORT-NEW-CURRENT'));assert.equal(created.length,0);return;
 }

 if(['nonfinite','unicode','credential_echo'].includes(input.mode)){
  noDownload(0);assert.equal(created.length,0);return;
 }
 assert(ids['task-record-download']&&!ids['task-record-download'].disabled,'Admitted read-only task cannot be exported');
 if(input.mode==='anchor_error'){
  ids['wc-prompt'].value='unsent private draft';ids['wc-retained-body'].textContent='unchanged pending UI marker';
  noDownload(0);assert.equal(created.length,1);assert(revoked.includes(created[0].url));
  assert.equal(ids['wc-prompt'].value,'unsent private draft');assert.equal(ids['wc-retained-body'].textContent,'unchanged pending UI marker');return;
 }

 if(input.mode==='budget'){
  // Controlled serializer pressure tests the final byte guard, not a backend-reachable record shape.
  evaluate(`const originalStringify=JSON.stringify;JSON.stringify=(value,...args)=>
   originalStringify(value&&value.schema==='abr.task-summary-export.v1'?{...value,oversized_test_padding:'x'.repeat(1024*1024)}:value,...args)`);
  noDownload(0);assert.equal(created.length,0);return;
 }

 if(input.mode==='forged_reference'){
  evaluate('window.pbatchTaskCenter.showTaskDetail('+JSON.stringify(first.tasks[0].task_id)+','+JSON.stringify(first.tasks[0])+')');
  noDownload(0);assert.equal(created.length,0);return;
 }
 if(input.mode==='projection')ids.detail.textContent=JSON.stringify({title:'DOM-UNTRUSTED-TITLE',token});
 download();const value=await latest(),serialized=flatten(value),url=downloads[0].url;
 assert(serialized.includes('EXPORT-LITERAL'));assert(!serialized.includes(token));
 assert(!serialized.includes('DOM-UNTRUSTED-TITLE'));
 for(const marker of ['DO-NOT-EXPORT-UNKNOWN','DO-NOT-EXPORT-PATH','DO-NOT-EXPORT-PLAN','DO-NOT-EXPORT-QUERY','DO-NOT-EXPORT-COST','DO-NOT-EXPORT-GOAL-STATEMENT'])assert(!serialized.includes(marker),marker);
 assert(serialized.includes('not_verified'));assert(serialized.includes('false'));assert(serialized.includes('null'));
 assert.equal(value.task.goal_links[0].acceptance,'operator_attested');assert.equal(value.verification.goal_acceptance,'not_verified');
 for(const key of ['request_search','search','data_dir','artifacts','observations','cost_detail'])assert(!serialized.includes(JSON.stringify(key)+':'),key);
 assert.equal(requests.length,1);
 if(input.mode==='projection'){
  const timer=timers.find(item=>item.delay===1000);assert(timer);timer.callback();assert(revoked.includes(url));
  ids['token-input'].value='different-fixture-credential';ids['token-form'].emit('submit');noDownload(1);
  assert(ids['task-record-download'].disabled);return;
 }
 if(input.mode==='auxiliary'){
  ids.goals.descendants('button')[0].emit('click');noDownload(1);assert(revoked.includes(url));return;
 }
 if(input.mode==='refresh_late'){
  const oldTimer=timers.find(item=>item.delay===1000);assert(oldTimer);
  evaluate('refresh(true)');noDownload(1);assert(revoked.includes(url));
  evaluate('refresh(true)');assert.equal(requests.length,3);await respond(2,input.views[1]);
  assert(!ids['task-record-download'].disabled);download();assert(flatten(await latest()).includes('EXPORT-NEW-CURRENT'));
  oldTimer.callback();assert(!revoked.includes(downloads.at(-1).url));
  await respond(1,first);download();assert(flatten(await latest()).includes('EXPORT-NEW-CURRENT'));return;
 }
 if(input.mode==='source'){
  ids.source.value='src-'+'b'.repeat(24);ids.source.emit('change');noDownload(1);assert(revoked.includes(url));return;
 }
 if(input.mode==='query'){
  ids['task-browser-query'].value='a changed query';ids['task-browser-form'].emit('submit');
  noDownload(1);assert(revoked.includes(url));return;
 }
 if(input.mode==='expired'){now+=15001;noDownload(1);return;}
 if(input.mode==='hidden'){document.visibilityState='hidden';addEvent('visibilitychange',documentEvents);noDownload(1);assert(revoked.includes(url));return;}
 if(input.mode==='pagehide'){addEvent('pagehide');noDownload(1);assert(revoked.includes(url));return;}
 throw Error('Unknown mode');
}
main().then(()=>console.log(JSON.stringify({result:'passed',mode:input.mode}))).catch(error=>{console.error(error.stack);process.exitCode=1;});
