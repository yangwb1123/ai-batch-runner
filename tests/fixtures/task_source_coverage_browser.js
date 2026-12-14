'use strict';
// This is a bounded delivered-script state model, not browser acceptance.
const assert=require('node:assert/strict'),vm=require('node:vm');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const requests=[],timers=[],documentEvents={},windowEvents={};let document;
class Element{
 constructor(tag){this.tagName=tag;this.children=[];this.listeners={};this.dataset={};this.attributes={};this.value='';this.disabled=false;this.hidden=false;this.open=false;this._text='';}
 set textContent(value){this._text=String(value);for(const child of this.children)child.parentElement=null;this.children=[];}
 get textContent(){return this._text+this.children.map(child=>child.textContent).join('\n');}
 get options(){return this.children.filter(child=>child.tagName==='option');}
 set innerHTML(value){throw Error('Untrusted HTML assignment is forbidden');}
 appendChild(child){this.children.push(child);child.parentElement=this;return child;}
 replaceChildren(...children){this._text='';for(const child of this.children)child.parentElement=null;this.children=children;for(const child of children)child.parentElement=this;}
 addEventListener(kind,callback){(this.listeners[kind]??=[]).push(callback);}
 dispatchEvent(event){for(const callback of this.listeners[event.type]||[])callback(event);return true;}
 emit(type){this.dispatchEvent({type,target:this,preventDefault(){}});}
 click(){if(!this.disabled)this.emit('click');}
 setAttribute(key,value){this.attributes[key]=String(value);if(key.startsWith('data-'))this.dataset[key.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]=String(value);}
 getAttribute(key){return this.attributes[key]??null;}
 removeAttribute(key){delete this.attributes[key];}
 descendants(tag){return this.children.flatMap(child=>[...(tag==='*'||child.tagName===tag?[child]:[]),...child.descendants(tag)]);}
 focus(){document.activeElement=this;}
 scrollIntoView(){}
 remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(child=>child!==this);}
}
const ids={};for(const name of input.ids){
 if(input.mode==='legacy'&&name.startsWith('task-source-coverage'))continue;
 ids[name]=new Element(name==='source'?'select':name==='snapshot-metadata'?'details':'section');ids[name].id=name;
}
for(const name of ['intent-detail','task-summary','task-record-export'])if(ids[name])ids[name].hidden=true;
document={getElementById:name=>ids[name]||null,createElement:tag=>new Element(tag),body:new Element('body'),
 visibilityState:'visible',activeElement:null,addEventListener(kind,callback){(documentEvents[kind]??=[]).push(callback);}};
const context=vm.createContext({document,location:{search:'?token=synthetic-coverage-token',href:'http://127.0.0.1/'},
 URL,URLSearchParams,TextEncoder:input.mode==='missing_encoder'?undefined:TextEncoder,TextDecoder,Uint8Array,Blob,AbortController,
 performance:{now:()=>1000},Event:input.mode==='missing_event'?undefined:class Event{constructor(type){this.type=type;}preventDefault(){}},
 Option:function(text,value){const node=new Element('option');node.textContent=text;node.value=value;return node;},
 fetch:(path,options)=>new Promise((resolve,reject)=>requests.push({path,options,resolve,reject})),
 setInterval:()=>1,clearInterval(){},setTimeout:(callback,delay)=>{const timer={callback,delay};timers.push(timer);return timer;},clearTimeout(){},
 addEventListener(kind,callback){(windowEvents[kind]??=[]).push(callback);}});context.window=context;
vm.runInContext(input.script,context,{timeout:1000});
const evaluate=code=>vm.runInContext(code,context,{timeout:1000}),tick=()=>new Promise(resolve=>setImmediate(resolve));
function response(view,status=200){
 let raw=JSON.stringify(view);if(input.mode==='nonfinite')raw=raw.replace('"__NONFINITE__"','1e999');
 const bytes=new TextEncoder().encode(raw);let done=false;
 return {ok:status===200,status,headers:{get:()=> 'application/json'},body:{getReader:()=>({
  read:async()=>done?{done:true}:(done=true,{done:false,value:bytes}),cancel:async()=>{},releaseLock(){}})},json:async()=>view};
}
async function respond(index,view,status){requests[index].resolve(response(view,status));await tick();await tick();}
function cards(){return ids['task-source-coverage-list'].descendants('article');}
function buttons(){return cards().flatMap(card=>card.descendants('button'));}
function event(type,where){for(const callback of where[type]||[])callback({preventDefault(){}});}
function empty(){assert.equal(cards().length,0);}
async function main(){
 assert.equal(requests.length,1);const first=input.views[0],panel=ids['snapshot-metadata'],coverage=ids['task-source-coverage'];
 if(input.mode==='array_source')first.sources[0]=[];
 if(input.mode==='array_feed')first.sources[0].coverage[0]=[];
 if(input.mode==='nonfinite')first.sources[0].coverage[0].records='__NONFINITE__';
 if(input.mode==='unicode')first.sources[0].name='\ud800';
 if(input.mode==='oversize')first.sources[0].name='x'.repeat(65537);
 if(input.mode==='projection'){
  first.sources[0].coverage.push({feed:'unknown-fixture',available:null,truncated:null,incomplete:null,malformed:null,records:null,error:null});
  first.sources[0].coverage.push({feed:'unread-unknown',available:false,truncated:false,incomplete:false,malformed:0,records:0,error:null});
  first.sources[0].coverage[1].path='DO-NOT-FETCH-FEED-PATH';first.sources[0].coverage[1].error='DO-NOT-RENDER-ERROR-TEXT';
 }
 await respond(0,first);
 if(input.mode==='legacy'){assert(!coverage);assert.equal(ids.tasks.descendants('tr').length,1);return;}
 if(input.mode==='missing_encoder'){
  assert.equal(buttons().length,0);return;
 }
 if(['array_source','array_feed','nonfinite','unicode','oversize'].includes(input.mode)){
  empty();assert(/不可用|无法|无效/.test(ids['task-source-coverage-note'].textContent));return;
 }
 assert(panel&&coverage,'Source coverage section or its native disclosure is missing');assert.equal(panel.open,false);assert.equal(cards().length,2);
 if(input.mode==='missing_event'){assert(buttons().every(button=>button.disabled));return;}
 assert(ids['task-source-coverage-list'].textContent.includes('COVERAGE-LITERAL'));
 assert.equal(ids['task-source-coverage-list'].descendants('a').length,0);assert.equal(requests.length,1);
 const stale=buttons()[1];assert(stale);panel.open=true;ids['task-browser-query'].focus();
 if(input.mode==='projection'){
  const text=ids['task-source-coverage-list'].textContent;assert(text.includes('已读取记录数'));assert(text.includes('未知'));
  assert(text.includes('未声明'));assert(text.includes('未发现记录文件'));assert(text.includes('已读取记录文件'));
  const unknown=cards()[0].descendants('*').find(node=>node.dataset.feed==='unknown-fixture');assert(unknown);
  assert(unknown.textContent.includes('未知'));assert(!unknown.textContent.includes('已读取记录文件'));assert(!unknown.textContent.includes('未发现记录文件'));
  assert(unknown.textContent.includes('已读取记录数，非任务数：未知'));
  assert(unknown.textContent.includes('截断：未知'));assert(unknown.textContent.includes('末尾未完成记录：未知'));
  const unread=cards()[0].descendants('*').find(node=>node.dataset.feed==='unread-unknown');assert(unread);
  assert(unread.textContent.includes('未读取记录文件（原因未知）'));assert(!unread.textContent.includes('未发现记录文件'));
  assert(unread.textContent.includes('截断：否'));assert(unread.textContent.includes('末尾未完成记录：否'));
  assert(unread.textContent.includes('损坏或拒绝记录数：0'));assert(unread.textContent.includes('读取错误标志：未知'));
  assert(!text.includes('DO-NOT-FETCH-FEED-PATH'));assert(!text.includes('DO-NOT-RENDER-ERROR-TEXT'));
  evaluate('refresh(true)');empty();await respond(1,input.views[1]);
  assert.equal(panel.open,true);assert.equal(document.activeElement,ids['task-browser-query']);return;
 }
 if(input.mode==='switch'){
  const foreign=input.views[2].sources[0].source_id,options=ids.source.options;
  ids.source.replaceChildren(...options.filter(option=>option.value!==foreign));stale.emit('click');assert.equal(requests.length,1);
  ids.source.replaceChildren(...options);cards()[1].setAttribute('data-source-id','src-'+'e'.repeat(24));stale.setAttribute('data-source-id','src-'+'e'.repeat(24));
  stale.emit('click');assert.equal(ids.source.value,input.views[2].sources[0].source_id);
  assert.equal(new URL(requests[1].path,'http://127.0.0.1/').searchParams.get('source'),foreign);
  assert.equal(requests.length,2);empty();await respond(1,input.views[2]);
  assert.equal(cards().length,1);assert.equal(buttons()[0].disabled,true);
  const count=requests.length;stale.emit('click');assert.equal(requests.length,count);return;
 }
 if(input.mode==='refresh_late'){
  evaluate('refresh(true)');empty();stale.emit('click');assert.equal(requests.length,2);
  evaluate('refresh(true)');await respond(2,input.views[1]);
  assert(ids['task-source-coverage-list'].textContent.includes('COVERAGE-NEWEST'));
  await respond(1,first);assert(!ids['task-source-coverage-list'].textContent.includes('COVERAGE-LITERAL'));
  const count=requests.length;stale.emit('click');assert.equal(requests.length,count);return;
 }
 if(input.mode==='failure'||input.mode==='denied'){
  evaluate('refresh(true)');empty();await respond(1,{error:'synthetic failure'},input.mode==='denied'?401:500);
 }else if(input.mode==='credential'){
  evaluate('refresh(true)');ids['token-input'].value='changed-synthetic-token';ids['token-form'].emit('submit');empty();
  await respond(1,first);empty();await respond(2,input.views[1]);assert(ids['task-source-coverage-list'].textContent.includes('COVERAGE-NEWEST'));
 }else if(input.mode==='hidden'){
  evaluate('refresh(true)');document.visibilityState='hidden';event('visibilitychange',documentEvents);empty();await respond(1,first);empty();
 }else if(input.mode==='pagehide'){
  evaluate('refresh(true)');event('pagehide',windowEvents);empty();await respond(1,first);empty();
 }else throw Error('Unknown test mode');
 const count=requests.length;stale.emit('click');assert.equal(requests.length,count);
}
main().then(()=>console.log(JSON.stringify({result:'passed',mode:input.mode}))).catch(error=>{console.error(error.stack);process.exitCode=1;});
