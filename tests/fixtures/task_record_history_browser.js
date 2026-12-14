'use strict';
// Delivered-script state model. The standalone getter case is defensive, not remote JSON evidence.
const assert=require('node:assert/strict'),vm=require('node:vm');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const requests=[],timers=[],downloads=[],objects=[],documentEvents={},windowEvents={};let now=1000,document;
class Element{
 constructor(tag){this.tagName=tag;this.children=[];this.listeners={};this.attributes={};this.dataset={};this.value='';this.disabled=false;this.hidden=false;this.open=false;this._text='';}
 set textContent(value){this._text=String(value);this.children=[];}
 get textContent(){return this._text+this.children.map(child=>child.textContent).join('\n');}
 get options(){return this.children.filter(child=>child.tagName==='option');}
 set innerHTML(value){throw Error('Untrusted HTML assignment is forbidden');}
 appendChild(child){if(this.id==='task-record-history-list'&&input.mode==='dom_error')throw Error('synthetic history DOM error');this.children.push(child);child.parentElement=this;return child;}
 replaceChildren(...children){if(this.id==='task-record-history-list'&&children.length&&input.mode==='dom_error')throw Error('synthetic history DOM error');this._text='';this.children=children;for(const child of children)child.parentElement=this;}
 addEventListener(type,callback){(this.listeners[type]??=[]).push(callback);}
 dispatchEvent(event){for(const callback of this.listeners[event.type]||[])callback(event);return true;}
 emit(type){this.dispatchEvent({type,target:this,preventDefault(){}});}
 click(){if(this.tagName==='a')downloads.push(objects.find(row=>row.url===this.href));else if(!this.disabled)this.emit('click');}
 setAttribute(key,value){this.attributes[key]=String(value);if(key.startsWith('data-'))this.dataset[key.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]=String(value);}
 getAttribute(key){return this.attributes[key]??null;}
 removeAttribute(key){delete this.attributes[key];}
 descendants(tag){return this.children.flatMap(child=>[...(tag==='*'||child.tagName===tag?[child]:[]),...child.descendants(tag)]);}
 focus(){document.activeElement=this;}
 scrollIntoView(){}
 remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(child=>child!==this);}
}
const ids={};for(const name of input.ids){if(input.mode==='legacy'&&name.startsWith('task-record-history'))continue;
 ids[name]=new Element(name==='source'?'select':name==='task-record-history'?'details':'section');ids[name].id=name;}
for(const name of ['intent-detail','task-summary','task-record-export','task-record-history'])if(ids[name])ids[name].hidden=true;
document={getElementById:name=>ids[name]||null,createElement:tag=>new Element(tag),body:new Element('body'),
 visibilityState:'visible',activeElement:null,addEventListener(type,callback){(documentEvents[type]??=[]).push(callback);}};
function MockURL(...args){return new URL(...args);}
if(input.mode!=='no_download'){MockURL.createObjectURL=blob=>{const row={url:'blob:history-'+objects.length,blob};objects.push(row);return row.url;};MockURL.revokeObjectURL=()=>{};}
const context=vm.createContext({document,location:{search:'?token=synthetic-history-token',href:'http://127.0.0.1/'},
 URL:MockURL,URLSearchParams,TextEncoder,TextDecoder,Uint8Array,Blob:input.mode==='no_download'?undefined:Blob,AbortController,
 performance:{now:()=>now},Event:class Event{constructor(type){this.type=type;}preventDefault(){}},
 Option:function(text,value){const node=new Element('option');node.textContent=text;node.value=value;return node;},
 fetch:(path,options)=>new Promise((resolve,reject)=>requests.push({path,options,resolve,reject})),
 setInterval:()=>1,clearInterval(){},setTimeout:(callback,delay)=>{const row={callback,delay,cleared:false};timers.push(row);return row;},clearTimeout:row=>{if(row)row.cleared=true;},
 addEventListener(type,callback){(windowEvents[type]??=[]).push(callback);}});context.window=context;
const evaluate=code=>vm.runInContext(code,context,{timeout:1000}),tick=()=>new Promise(resolve=>setImmediate(resolve));
const entries=[0,null,-1,1e15].map((ts,index)=>({ts,feed:'agents',status:index?'running':'',stage:['HISTORY-FIRST <img src=x>','HISTORY-SECOND','HISTORY-THIRD','HISTORY-LAST'][index],phase:index?'execution':null,attempt:[0,'round:run',null,2][index],record_ref:String(index+1).repeat(32)}));
function response(view){const bytes=new TextEncoder().encode(JSON.stringify(view));let done=false;return {ok:true,status:200,headers:{get:()=> 'application/json'},body:{getReader:()=>({read:async()=>done?{done:true}:(done=true,{done:false,value:bytes}),cancel:async()=>{},releaseLock(){}})},json:async()=>view};}
async function respond(index,view){requests[index].resolve(response(view));await tick();await tick();}
function rows(){return ids['task-record-history-list'].descendants('li');}
function unreadable(){assert(ids['task-record-history'].hidden);assert.equal(rows().length,0);}
function event(type,where){for(const callback of where[type]||[])callback({preventDefault(){}});}
async function exportSummary(){ids['task-record-download'].emit('click');assert.equal(downloads.length,1);const value=JSON.parse(await downloads[0].blob.text());assert.equal(value.schema,'abr.task-summary-export.v1');assert(!JSON.stringify(value).includes('HISTORY-FIRST'));}
async function defensive(){
 context.$=name=>document.getElementById(name);context.taskHistory={};evaluate(input.history_script);
 const valid={observations:entries,analysis:{partial_window:false}};context.historyRow=valid;evaluate('taskHistory.show(historyRow)');assert.equal(rows().length,4);
 const bad=[{observations:[[]]},{observations:new Array(33).fill(entries[0])},{observations:[{...entries[0],ts:Infinity}]},{observations:[{...entries[0],ts:'0'}]},{observations:[{...entries[0],ts:1e15+1}]},{observations:[{...entries[0],attempt:-1}]},{observations:[{...entries[0],attempt:Number.MAX_SAFE_INTEGER+1}]},{observations:[{...entries[0],stage:'\ud800'}]},{observations:[{...entries[0],record_ref:'INVALID'}]},{observations:entries,analysis:[]}];
 for(const row of bad){context.historyRow=row;evaluate('taskHistory.show(historyRow)');assert.equal(rows().length,0);assert(/不可用|无效|无法/.test(ids['task-record-history-note'].textContent));}
 let reads=0;const guarded={...entries[0]};Object.defineProperty(guarded,'stage',{get(){reads++;throw Error('getter must not run');}});context.historyRow={observations:[guarded]};evaluate('taskHistory.show(historyRow)');assert.equal(reads,0);assert.equal(rows().length,0);
 context.historyRow={};evaluate('taskHistory.show(historyRow)');assert(ids['task-record-history-note'].textContent.includes('未提供'));return;
}
async function main(){
 if(input.mode==='defensive_projector')return defensive();
 evaluate(input.script);assert.equal(requests.length,1);const first=input.views[0],panel=ids['task-record-history'];
 first.tasks[0].observations=entries;first.tasks[0].analysis.partial_window=false;first.tasks[0].flow.next_stage='DECLARED-NEXT-NOT-OBSERVED';
 if(input.mode==='missing')first.tasks[0].observations=null;
 if(input.mode==='empty')first.tasks[0].observations=[];
 if(input.mode==='oversize')first.tasks[0].observations=new Array(33).fill(entries[0]);
 const revised=input.views[1];revised.tasks[0].observations=[{...entries[0],stage:'HISTORY-NEWEST'}];
 await respond(0,first);ids.tasks.descendants('button')[0].emit('click');
 if(input.mode==='legacy'){assert(!panel);await exportSummary();return;}
 assert(panel);assert.equal(panel.open,false);
 if(input.mode==='missing'){assert.equal(rows().length,0);assert(ids['task-record-history-note'].textContent.includes('未提供'));return;}
 if(input.mode==='empty'){assert.equal(rows().length,0);assert(/返回 0|返回0/.test(ids['task-record-history-note'].textContent));return;}
 if(input.mode==='oversize'||input.mode==='dom_error'){assert.equal(rows().length,0);assert(/不可用|无效|无法/.test(ids['task-record-history-note'].textContent));assert(!ids['task-record-download'].disabled);await exportSummary();return;}
 assert(!panel.hidden);
 assert.equal(rows().length,4);assert.deepEqual(rows().map(row=>row.getAttribute('data-record-ref')),entries.map(row=>row.record_ref));
 const text=ids['task-record-history-list'].textContent;assert(text.includes('1970-01-01'));assert(text.includes('1969-12-31'));assert(text.includes('1000000000000000'));assert(text.includes('日期不可'));assert(text.includes('round:run'));assert.equal(ids['task-record-history-list'].descendants('a').length,0);
 assert(!text.includes('DECLARED-NEXT-NOT-OBSERVED'));
 assert(ids['task-record-history-note'].textContent.includes('32'));assert(ids['task-record-history-note'].textContent.includes('未返回'));assert.equal(requests.length,1);
 if(input.mode==='projection'){ids.detail.textContent='forged DOM detail';assert(rows()[0].textContent.includes('HISTORY-FIRST'));await exportSummary();return;}
 if(input.mode==='no_download'){assert(ids['task-record-download'].disabled);return;}
 if(input.mode==='forged'){evaluate('window.pbatchTaskCenter.showTaskDetail('+JSON.stringify(first.tasks[0].task_id)+','+JSON.stringify(first.tasks[0])+')');unreadable();return;}
 if(input.mode==='auxiliary'){ids.goals.descendants('button')[0].emit('click');unreadable();return;}
 if(input.mode==='refresh_late'){
  panel.open=true;ids['wc-prompt'].value='untouched draft';ids['wc-prompt'].focus();evaluate('refresh(true)');unreadable();evaluate('refresh(true)');await respond(2,revised);
  assert.equal(panel.open,true);assert.equal(document.activeElement,ids['wc-prompt']);assert.equal(ids['wc-prompt'].value,'untouched draft');assert.equal(rows().length,1);assert(rows()[0].textContent.includes('HISTORY-NEWEST'));
  await respond(1,first);assert.equal(rows().length,1);assert(rows()[0].textContent.includes('HISTORY-NEWEST'));return;
 }
 if(input.mode==='source'){ids.source.value='src-'+'e'.repeat(24);ids.source.emit('change');}
 else if(input.mode==='query'){ids['task-browser-query'].value='changed query';ids['task-browser-form'].emit('submit');}
 else if(input.mode==='credential'){ids['token-input'].value='changed-synthetic-token';ids['token-form'].emit('submit');}
 else if(input.mode==='hidden'){evaluate('refresh(true)');document.visibilityState='hidden';event('visibilitychange',documentEvents);await respond(1,first);}
 else if(input.mode==='pagehide'){evaluate('refresh(true)');event('pagehide',windowEvents);await respond(1,first);}
 else if(input.mode==='expired'){now+=15001;const timer=timers.filter(row=>row.delay===15000&&!row.cleared).at(-1);assert(timer);timer.callback();}
 else throw Error('Unknown mode');unreadable();
}
main().then(()=>console.log(JSON.stringify({result:'passed',mode:input.mode}))).catch(error=>{console.error(error.stack);process.exitCode=1;});
