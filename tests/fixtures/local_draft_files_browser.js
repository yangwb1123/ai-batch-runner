'use strict';
// Isolated DOM/stream model: actual File selection and download are covered in Chrome.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {webcrypto,createHash}=require('node:crypto');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
let now=100,document,heldContext=null,dropSend=false,hiddenReceipt='',epoch='context-'+ 'a'.repeat(32);
const ids={},windowEvents={},documentEvents={},requests=[],downloads=[],blobs=new Map(),revoked=[],timers=[];
const sourceId='src-'+'a'.repeat(24),sessionId='mb-'+'1'.repeat(32),secondSession='mb-'+'3'.repeat(32),jobId='job-'+'2'.repeat(32);
const receipts=new Map();let sendCount=0,sessionState='idle';
function listen(store,kind,callback){(store[kind]||(store[kind]=[])).push(callback);}
function emit(store,kind,event={}){for(const callback of store[kind]||[])callback(event);}
class Element{
 constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.listeners={};this._value='';this._disabled=false;this._text='';this.hidden=false;this.checked=false;this.files=[];this.attributes={};}
 set value(value){this._value=this.tagName==='TEXTAREA'?String(value).replace(/\r\n?/g,'\n'):String(value);if(this.fileInput&&!value)this.files=[];}
 get value(){return this._value;}
 set disabled(value){this._disabled=!!value;if(value&&document&&document.activeElement===this)document.activeElement=document.body;}
 get disabled(){return this._disabled;}
 set textContent(value){this._text=String(value);this.children=[];}
 get textContent(){return this._text+this.children.map(child=>child.textContent).join('\n');}
 set innerHTML(value){throw Error('Untrusted file content must stay literal');}
 appendChild(child){this.children.push(child);return child;}
 replaceChildren(...children){this.children=children;this._text='';}
 addEventListener(kind,callback){listen(this.listeners,kind,callback);}
 emit(kind,event={}){emit(this.listeners,kind,{target:this,currentTarget:this,preventDefault(){},...event});}
 setAttribute(name,value){this.attributes[name]=String(value);} removeAttribute(name){delete this.attributes[name];}
 focus(){document.activeElement=this;} scrollIntoView(){} remove(){}
 click(){if(this.disabled)return;if(this.href)downloads.push({href:this.href,name:this.download});this.emit('click');}
}
for(const id of input.ids)ids[id]=new Element(['wc-prompt','wc-draft-preview'].includes(id)?'textarea':'section');
ids.source=new Element('select');ids['wc-draft-file'].fileInput=true;
document={visibilityState:'visible',hidden:false,activeElement:null,body:new Element('body'),
 getElementById:id=>ids[id]||null,createElement:tag=>new Element(tag),
 addEventListener:(kind,callback)=>listen(documentEvents,kind,callback)};
const blobURL={createObjectURL(blob){const url='blob:local-draft-'+blobs.size;blobs.set(url,blob);return url;},revokeObjectURL(url){revoked.push(url);}};
function setTimer(callback,delay){const timer={callback,due:now+Number(delay),cleared:false};timers.push(timer);return timer;}
function advance(value){now+=value;for(const timer of timers)if(!timer.cleared&&timer.due<=now){timer.cleared=true;timer.callback();}}
function configuration(){return {enabled:true,context:epoch,workspace:'/synthetic/current',source_id:sourceId,
 configuration:{agent:'synthetic',provider:'synthetic',model:'fixture',runtime:'fixture',timeout_seconds:30},
 limits:{sessions:4,requests:128,prompt_bytes:16384,ordinary_request_limit:124},
 capacity:{active_sessions:1,session_limit:4,retained_sessions:2,retained_limit:8,retired_sessions:0}};}
function summary(id=sessionId){return {session_id:id,name:'owned session',created_at:'now',managed:true,status:sessionState,
 controllable:sessionState==='idle',active_job_id:'',active_turn_id:'',active_job_state:'',can_send:sessionState==='idle',can_cancel:false,error:'',can_close:sessionState==='idle',last_job_id:''};}
function detail(id){return {...summary(id),active_text:'',active_text_is_excerpt:true,turns:[],events:[],
 coverage:{turns_returned:0,turns_available_in_manager_window:0,events_returned:0,events_available_in_manager_window:0,history_is_bounded:true,reply_byte_limit:16384}};}
function response(data,status=200){return new Response(JSON.stringify({data}),{status,headers:{'Content-Type':'application/json'}});}
async function fakeFetch(path,options){
 const record={path,method:options.method||'GET',body:options.body||'',headers:{...options.headers}};requests.push(record);
 assert(!path.includes('token='));
 if(path.endsWith('/context')){if(heldContext)return new Promise(resolve=>heldContext.push(()=>resolve(response(configuration()))));return response(configuration());}
 if(record.method==='GET'){
  if(path.endsWith('/sessions'))return response([summary(),summary(secondSession)]);
  if(path.endsWith('/sessions/'+sessionId))return response(detail(sessionId));
  if(path.endsWith('/sessions/'+secondSession))return response(detail(secondSession));
  if(path.endsWith('/requests'))return response([...receipts.values()]);
  const key=path.split('/').pop();if(key===hiddenReceipt||!receipts.has(key))return new Response('{"error":"hidden receipt"}',{status:404,headers:{'Content-Type':'application/json'}});
  return response(receipts.get(key));
 }
 assert(path.endsWith('/turn'),'draft controls must not create or close sessions');sendCount++;
 const key=record.headers['Idempotency-Key'];assert(/^wc-[a-f0-9]{32}$/.test(key));
 const value={request_id:key,body_sha256:createHash('sha256').update(record.body).digest('hex'),action:'send',target:sessionId,
  status:'completed',http_status:202,result:{session_id:sessionId,job_id:jobId,turn_id:'',state:'running'},error:null};
 receipts.set(key,value);if(dropSend){hiddenReceipt=key;throw Error('synthetic lost write response');}return response(value,202);
}
const context=vm.createContext({$:id=>ids[id]||null,document,source:ids.source,token:'synthetic-local-token',connected:true,authBlocked:false,
 requestVersion:0,pending:null,busy:false,stopPolling(){},clearView(){},noteDenied(){},
 TextEncoder,TextDecoder,Uint8Array,AbortController,crypto:webcrypto,performance:{now:()=>now},fetch:fakeFetch,
 console,Date,JSON,Error,Promise,Map,Set,Blob,URL:blobURL,setTimeout:setTimer,clearTimeout(timer){if(timer)timer.cleared=true;},
 addEventListener:(kind,callback)=>listen(windowEvents,kind,callback)});
context.window=context;
vm.runInContext('let workspaceControl;'+input.script,context,{timeout:1000});
const evaluate=code=>vm.runInContext(code,context,{timeout:1000});
const pause=()=>new Promise(resolve=>setTimeout(resolve,1));
async function until(predicate){for(let index=0;index<500;index++){if(predicate())return;await pause();}throw Error('Model did not settle: '+ids['wc-draft-note'].textContent+' / '+ids['wc-problem'].textContent);}
async function refresh(){evaluate("workspaceControl.host('tasks')");await until(()=>!ids['wc-refresh'].disabled&&!ids['wc-access'].textContent.includes('正在重新核对'));}
async function select(id=sessionId){ids['wc-session'].value=id;ids['wc-session'].emit('change');await until(()=>ids['wc-current'].textContent.includes(id));}
function editor(value){ids['wc-prompt'].value=value;ids['wc-prompt'].emit('input');}
function preview(value){ids['wc-draft-preview'].value=value;ids['wc-draft-preview'].emit('input');}
function file(value,options={}){
 const bytes=typeof value==='string'?new TextEncoder().encode(value):value;
 let reads=0,cancelled=0,release;
 const chunks=options.chunks||[bytes];
 return {name:options.name||'draft.txt',size:options.size===undefined?bytes.length:options.size,
  get reads(){return reads;},get cancelled(){return cancelled;},release(){if(release)release({done:false,value:bytes});},
  stream(){if(options.openDelay)advance(options.openDelay);return {getReader(){return {
   read(){reads++;if(options.late)return new Promise(resolve=>release=resolve);return Promise.resolve(reads>chunks.length?{done:true}:{done:false,value:chunks[reads-1]});},
   cancel(){cancelled++;return Promise.resolve();},releaseLock(){}};}};}};
}
function choose(selected){ids['wc-draft-file'].files=[selected];ids['wc-draft-file'].value='fakepath';ids['wc-draft-file'].emit('change');}
async function ready(selected){choose(selected);await until(()=>!ids['wc-draft-preview-box'].hidden);}
function apply(){ids['wc-draft-apply'].emit('click');}
async function save(){const before=downloads.length;ids['wc-draft-save'].emit('click');assert.equal(downloads.length,before+1);const last=downloads.at(-1);return {download:last,bytes:Buffer.from(await blobs.get(last.href).arrayBuffer())};}
function noWrites(){assert.equal(requests.filter(row=>row.method==='POST').length,0);assert.equal(sendCount,0);}
async function roundtrip(){
 const initial='existing Δ🙂\n<script>literal</script>';editor(initial);
 const saved=await save();assert.deepEqual(saved.bytes,Buffer.from(initial));assert(saved.download.name.endsWith('.txt'));
 await ready(file('literal <img src=probe.invalid> Δ🙂'));preview('reviewed new scope');editor('latest manual draft');apply();
 assert.equal(ids['wc-prompt'].value,'latest manual draft\n\nreviewed new scope');apply();
 assert.equal(ids['wc-prompt'].value,'latest manual draft\n\nreviewed new scope');assert(ids['wc-draft-preview-box'].hidden);noWrites();
 const current=await save();assert(!revoked.includes(current.download.href));
 advance(1001);assert(revoked.includes(saved.download.href)&&revoked.includes(current.download.href));
}
async function lfNotice(){
 await ready(file('a\r\nb\rc'));assert.equal(ids['wc-draft-preview'].value,'a\nb\nc');assert(ids['wc-draft-note'].textContent.includes('LF'));apply();
 assert.equal(ids['wc-prompt'].value,'a\nb\nc');assert.deepEqual((await save()).bytes,Buffer.from('a\nb\nc'));noWrites();
}
async function encoding(){
 editor('retain original');
 for(const bytes of [new Uint8Array([255]),new Uint8Array([239,187,191,65]),new TextEncoder().encode('a\u0000b'),new TextEncoder().encode('a\u202eb'),new Uint8Array()]){
  const selected=file(bytes);choose(selected);await pause();await pause();
  assert(ids['wc-draft-preview-box'].hidden);assert.equal(ids['wc-prompt'].value,'retain original');assert(ids['wc-draft-note'].textContent);}
 await ready(file('界',{chunks:[new Uint8Array([231]),new Uint8Array([149]),new Uint8Array([140])]}));
 assert.equal(ids['wc-draft-preview'].value,'界');noWrites();
}
async function byteLimit(){
 await ready(file('x'.repeat(16384)));assert.equal(ids['wc-draft-preview'].value.length,16384);ids['wc-draft-discard'].emit('click');
 editor('retain original');choose(file('x'.repeat(16385)));await pause();assert(ids['wc-draft-preview-box'].hidden);assert.equal(ids['wc-prompt'].value,'retain original');noWrites();
}
async function chunkLimit(){
 await ready(file('a'.repeat(128),{chunks:Array.from({length:128},()=>new Uint8Array([97]))}));ids['wc-draft-discard'].emit('click');
 const selected=file('a'.repeat(129),{chunks:Array.from({length:129},()=>new Uint8Array([97]))});choose(selected);await until(()=>selected.cancelled>0);
 assert(ids['wc-draft-preview-box'].hidden);noWrites();
}
async function deadline(){
 editor('retain original');const selected=file('late',{late:true});choose(selected);await until(()=>selected.reads===1);advance(5001);
 await until(()=>selected.cancelled>0);selected.release();await pause();assert(ids['wc-draft-preview-box'].hidden);assert.equal(ids['wc-prompt'].value,'retain original');noWrites();
}
async function slowOpen(){
 editor('retain original');const selected=file('late',{openDelay:5001});choose(selected);await pause();await pause();
 assert(ids['wc-draft-preview-box'].hidden);assert.equal(ids['wc-prompt'].value,'retain original');assert(ids['wc-draft-note'].textContent);noWrites();
}
async function invalidPreview(){
 editor('retain original');await ready(file('safe draft'));preview('\ud800');apply();
 assert.equal(ids['wc-prompt'].value,'retain original');assert(!ids['wc-draft-preview-box'].hidden);noWrites();
}
async function overflow(){
 editor('x'.repeat(16380));await ready(file('too much'));apply();assert.equal(ids['wc-prompt'].value,'x'.repeat(16380));
 assert(!ids['wc-draft-preview-box'].hidden);editor('latest');apply();assert.equal(ids['wc-prompt'].value,'latest\n\ntoo much');noWrites();
}
async function refreshFocus(){
 await ready(file('keep preview'));preview('current edit');ids['wc-draft-preview'].focus();heldContext=[];evaluate("workspaceControl.host('tasks')");await until(()=>heldContext.length===1);
 assert(ids['wc-draft-save'].disabled&&ids['wc-draft-file'].disabled&&ids['wc-draft-apply'].disabled);
 assert.equal(document.activeElement,ids['wc-draft-preview']);assert.equal(ids['wc-draft-preview'].value,'current edit');
 const release=heldContext[0];heldContext=null;release();await until(()=>!ids['wc-draft-apply'].disabled);
 assert.equal(document.activeElement,ids['wc-draft-preview']);noWrites();
}
async function unload(){
 const empty={preventDefault(){this.prevented=true;}};emit(windowEvents,'beforeunload',empty);assert(!empty.prevented);
 editor('keep this draft');await ready(file('keep this preview'));const event={preventDefault(){this.prevented=true;}};
 emit(windowEvents,'beforeunload',event);assert(event.prevented);assert.equal(event.returnValue,'');
 assert.equal(ids['wc-prompt'].value,'keep this draft');assert.equal(ids['wc-draft-preview'].value,'keep this preview');noWrites();
}
async function unknown(){
 await select();editor('original uncertain body');dropSend=true;ids['wc-send-form'].emit('submit');await until(()=>!ids['wc-lookup'].disabled);
 const sent=requests.find(row=>row.method==='POST'),original=ids['wc-retained-body'].textContent;
 assert(ids['wc-draft-save'].disabled&&ids['wc-draft-file'].disabled&&ids['wc-draft-apply'].disabled);
 ids['wc-draft-save'].emit('click');choose(file('untrusted replacement'));apply();await pause();
 assert.equal(ids['wc-retained-body'].textContent,original);assert.equal(sendCount,1);assert.equal(requests.find(row=>row.method==='POST').body,sent.body);
 assert.equal(requests.find(row=>row.method==='POST').headers['Idempotency-Key'],sent.headers['Idempotency-Key']);assert.equal(downloads.length,0);
}
async function late(kind){
 editor('old target draft');const selected=file('late private file',{late:true});choose(selected);await until(()=>selected.reads===1);
 if(kind==='session'){ids['wc-session'].value=sessionId;ids['wc-session'].emit('change');}
 else if(kind==='source'){ids.source.value='src-'+'b'.repeat(24);evaluate("workspaceControl.host('scope')");}
 else if(kind==='epoch'){epoch='context-'+'b'.repeat(32);await refresh();}
 else if(kind==='credential'){evaluate("token='new-synthetic-token'; workspaceControl.host('credential')");}
 else if(kind==='hidden'){document.visibilityState='hidden';document.hidden=true;emit(documentEvents,'visibilitychange');}
 else emit(windowEvents,'pagehide');
 selected.release();await pause();await pause();assert(ids['wc-draft-preview-box'].hidden);assert(!ids['wc-prompt'].value.includes('late private file'));noWrites();
}
async function closeConsent(){
 await select();editor('old draft');await ready(file('addition'));ids['wc-confirm-close'].checked=true;ids['wc-confirm-close'].emit('change');
 ids['wc-discard-draft'].checked=true;ids['wc-discard-draft'].emit('change');assert(!ids['wc-close'].disabled);apply();
 assert(ids['wc-close'].disabled&&!ids['wc-confirm-close'].checked&&!ids['wc-discard-draft'].checked);noWrites();
}
async function closedBackup(){
 await select();editor('keep closed-session draft');sessionState='closed';await refresh();
 assert(!ids['wc-draft-save'].disabled);assert(ids['wc-draft-file'].disabled);assert.deepEqual((await save()).bytes,Buffer.from('keep closed-session draft'));noWrites();
}
async function main(){
 await refresh();
 const cases={roundtrip,lf_notice:lfNotice,encoding,byte_limit:byteLimit,chunk_limit:chunkLimit,deadline,slow_open:slowOpen,
  preview_invalid:invalidPreview,overflow,refresh_focus:refreshFocus,unload,unknown,close_consent:closeConsent,closed_backup:closedBackup};
 if(input.mode.startsWith('late_'))await late(input.mode.slice(5));else await cases[input.mode]();
 assert(!requests.some(row=>row.path.includes('synthetic-local-token')));
 console.log(JSON.stringify({result:'passed',model_only:true,tokens_in_urls:false,mode:input.mode}));
}
main().catch(error=>{console.error(error.stack);process.exitCode=1;});
