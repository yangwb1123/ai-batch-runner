'use strict';
// Delivered-script state regressions with a minimal DOM; never real-browser evidence.
const assert=require('node:assert/strict'),vm=require('node:vm');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const focused=[],scrolled=[],requests=[],intervals=[];
let document;
class Element{
 constructor(tag){this.tagName=tag;this.children=[];this.listeners={};this.value='';this.hidden=false;this.open=false;this._text='';}
 set textContent(value){this._text=String(value);this.children=[];}
 get textContent(){return this._text+this.children.map(child=>child.textContent).join('\n');}
 set innerHTML(value){throw Error('HTML injection is forbidden');}
 appendChild(child){this.children.push(child);return child;}
 replaceChildren(...children){this._text='';this.children=children;}
 addEventListener(kind,callback){this.listeners[kind]=callback;}
 emit(kind){if(this.listeners[kind])this.listeners[kind]({preventDefault(){}});}
 descendants(tag){return this.children.flatMap(child=>[...(child.tagName===tag?[child]:[]),...child.descendants(tag)]);}
 focus(options){focused.push({id:this.id,options});document.activeElement=this;}
 scrollIntoView(options){scrolled.push({id:this.id,options});}
}
const ids={};
const missing=input.mode==='legacy'?new Set(['task-navigation','task-workspace','record-details-panel','record-raw','more-observations']):new Set();
for(const name of input.ids){if(!missing.has(name)){ids[name]=new Element(name==='source'?'select':'section');ids[name].id=name;}}
ids['intent-detail'].hidden=true;ids['task-summary'].hidden=true;
document={getElementById:name=>ids[name]||null,createElement:tag=>new Element(tag),visibilityState:'visible',activeElement:null,addEventListener(){}};
const context=vm.createContext({document,location:{search:'?token=fixture-layout-token'},URLSearchParams,AbortController,
 Option:function(text,value){const node=new Element('option');node.textContent=text;node.value=value;return node;},
 fetch:(path,options)=>new Promise((resolve,reject)=>requests.push({path,options,resolve,reject})),
 setInterval:(callback,delay)=>{intervals.push({callback,delay});return intervals.length;},clearInterval(){},
 setTimeout(){return {};},clearTimeout(){},addEventListener(){}});
context.window=context;
vm.runInContext(input.script,context,{timeout:1000});
const evaluate=code=>vm.runInContext(code,context,{timeout:1000});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function respond(index,view){requests[index].resolve({ok:true,status:200,json:async()=>view});await tick();await tick();}
function texts(){return Object.values(ids).map(node=>node.textContent).join('\n');}
async function main(){
 assert.equal(requests.length,1);await respond(0,input.views[0]);
 ids.tasks.descendants('button')[0].emit('click');assert(!ids['task-summary'].hidden);
 if(input.mode==='task_refresh'){
  assert.equal(focused.at(-1).id,'task-summary');assert.equal(scrolled.at(-1).id,'task-summary');
  assert.equal(ids['record-raw'].open,false);ids['record-raw'].open=true;ids['more-observations'].open=true;
 }else{
  ids.intents.descendants('button')[0].emit('click');
  assert(ids['task-summary'].hidden);assert.equal(ids['task-summary'].children.length,0);
  assert.equal(JSON.parse(ids.detail.textContent).intent_id,input.views[0].intents[0].intent_id);
  if(input.mode!=='legacy'){
   assert.equal(ids['record-raw'].open,true);assert.equal(focused.at(-1).id,'record-details-panel');
   assert.equal(scrolled.at(-1).id,'record-details-panel');ids['record-raw'].open=false;ids['more-observations'].open=true;
  }
 }
 const count=focused.length,scrollCount=scrolled.length;
 document.activeElement=ids['wc-prompt'];ids['wc-prompt'].value='keep the current unsent draft';
 evaluate('refresh(true)');assert.equal(requests.length,2);
 assert.equal(ids.tasks.children.length,0);assert.equal(ids.intents.children.length,0);
 assert(!texts().includes('LAYOUT-TASK-OLD'));assert(!texts().includes('LAYOUT-HISTORY-OLD'));
 await respond(1,input.views[1]);
 assert.equal(focused.length,count);assert.equal(scrolled.length,scrollCount);
 assert.equal(document.activeElement,ids['wc-prompt']);assert.equal(ids['wc-prompt'].value,'keep the current unsent draft');
 if(input.mode==='task_refresh'){
  assert.equal(ids['record-raw'].open,true);assert.equal(ids['more-observations'].open,true);
  assert.equal(JSON.parse(ids.detail.textContent).title,'LAYOUT-TASK-NEW');
 }else{
  assert.equal(JSON.parse(ids.detail.textContent).status,'revoked');assert(!texts().includes('LAYOUT-HISTORY-OLD'));
  if(input.mode!=='legacy'){assert.equal(ids['record-raw'].open,false);assert.equal(ids['more-observations'].open,true);}
 }
 assert.equal(requests.length,2);assert(requests.every(row=>!row.options.method||row.options.method==='GET'));
 assert.equal(Object.values(ids).flatMap(node=>node.descendants('script').concat(node.descendants('img'))).length,0);
 console.log(JSON.stringify({result:'passed',mode:input.mode,requests:requests.length,focus_calls:focused.length}));
}
main().catch(error=>{console.error(error.stack);process.exitCode=1;});
