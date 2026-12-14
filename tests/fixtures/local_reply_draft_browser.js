'use strict';
// Reuse the existing isolated transport/DOM model without altering its regressions.
const replyFS=require('node:fs'),replyPath=require('node:path');
const replyBase=replyFS.readFileSync(replyPath.join(__dirname,'local_draft_files_browser.js'),'utf8');
const replyBoundary='async function roundtrip(){';
if(replyBase.split(replyBoundary).length!==2)throw Error('Draft model boundary changed');
const replyMarker='// REPLY CASES\n';
const replyCases=replyFS.readFileSync(__filename,'utf8').split(replyMarker)[1];
if(!replyCases)throw Error('Reply cases missing');
Function('require','__filename','__dirname',replyBase.split(replyBoundary)[0]+replyCases)(require,__filename,__dirname);
return;
// REPLY CASES
const replyText='已读回复 Δ🙂 <script>window.replyExecuted=true</script>';
const turn={job_id:jobId,turn_id:'turn-reply-1',status:'completed',prompt:'PRIVATE ORIGINAL PROMPT',
 prompt_is_excerpt:true,text:replyText,text_truncated:false,reason:''};
let records=[{...turn}],otherRecords=[{...turn}],activeJob='',activeState='';
const baseSummary=summary,baseDetail=detail;
summary=id=>({...baseSummary(id),active_job_id:activeJob,active_turn_id:activeJob?'turn-active':'',
 active_job_state:activeState,can_send:!activeJob,can_cancel:!!activeJob,last_job_id:records.at(-1)?.job_id||''});
detail=id=>{const turns=JSON.parse(JSON.stringify(id===secondSession?otherRecords:records));
 return {...baseDetail(id),active_text:activeJob?'ACTIVE EXCERPT MUST NOT BE QUOTED':'',turns,
  coverage:{turns_returned:turns.length,turns_available_in_manager_window:turns.length,
   events_returned:0,events_available_in_manager_window:0,history_is_bounded:true,reply_byte_limit:16384}};};
function descendants(element){return [element,...element.children.flatMap(descendants)];}
function buttons(){return [ids['wc-current'],ids['wc-turns']].flatMap(descendants).filter(
 element=>String(element.className||'').split(/\s+/).includes('wc-reply-draft'));}
function button(){assert([ids['wc-current'],ids['wc-turns']].some(element=>element.textContent.includes(replyText))||records[0].text!==replyText,'fixture reply is not rendered');
 const value=buttons()[0];assert(value,'已读终结回复缺少“引用这条回复起草”入口');return value;}
function quoted(){assert(!ids['wc-draft-preview-box'].hidden,'reply preview is not visible');return ids['wc-draft-preview'].value;}
function field(value,name){const match=value.match(new RegExp('"'+name+'"\\s*:\\s*("(?:[^"\\\\]|\\\\.)*"|true|false)'));
 assert(match,'missing public reply metadata '+name);return JSON.parse(match[1]);}
function prepare(){button().click();return quoted();}
async function observe(){await refresh();await until(()=>!ids['wc-refresh'].disabled);}
async function quote(){
 const before=requests.length;const value=prepare();assert.equal(requests.length,before,'preparation must not fetch');
 for(const part of [sessionId,jobId,turn.turn_id,'completed'])assert(value.includes(part),part);
 assert.equal(field(value,'reply_excerpt'),replyText);assert.equal(field(value,'source_text_truncated'),false);
 assert.equal(field(value,'local_excerpt_truncated'),false);for(const part of ['目标','范围','验收','[请补充]'])assert(value.includes(part));
 assert(!value.includes(turn.prompt)&&!value.includes(epoch)&&!value.includes('synthetic-local-token'));
 assert.equal(ids['wc-draft-preview-caption'].textContent,'后续指令预览（可编辑）');
 assert.equal(ids['wc-prompt'].value,'');assert(Buffer.byteLength(value)<=8192);noWrites();
}
async function eligibility(){
 for(const state of ['completed','failed','cancelled']){records=[{...turn,status:state}];await observe();assert(buttons().length>0);prepare();ids['wc-draft-discard'].click();}
 for(const state of ['queued','running','interrupting','unknown']){records=[{...turn,status:state}];await observe();assert.equal(buttons().length,0,state);}
 for(const value of ['', ' \n\t']){records=[{...turn,text:value}];await observe();assert.equal(buttons().length,0);}
 records=[{...turn}];activeJob=jobId;activeState='running';sessionState='running';await observe();assert.equal(buttons().length,0);
 records=[{...turn,job_id:'job-'+'4'.repeat(32)}];await observe();assert(buttons().length>0);prepare();assert(!quoted().includes('ACTIVE EXCERPT'));noWrites();
}
async function latestAppend(){
 editor('original');prepare();preview('edited follow-up Δ🙂');editor('latest manual draft');const before=requests.length;apply();
 assert.equal(ids['wc-prompt'].value,'latest manual draft\n\nedited follow-up Δ🙂');
 assert(ids['wc-draft-preview-box'].hidden);apply();assert.equal(ids['wc-prompt'].value,'latest manual draft\n\nedited follow-up Δ🙂');
 assert.equal(requests.length,before);assert.equal(document.activeElement,ids['wc-prompt']);noWrites();
}
async function additionLimit(){
 editor('original');prepare();preview('界'.repeat(2731));apply();
 assert.equal(ids['wc-prompt'].value,'original');assert.equal(quoted(),'界'.repeat(2731));
 preview('x'.repeat(8192));apply();assert.equal(ids['wc-prompt'].value,'original\n\n'+'x'.repeat(8192));noWrites();
}
async function totalLimit(){
 editor('x'.repeat(16380));prepare();preview('addition');apply();assert.equal(ids['wc-prompt'].value,'x'.repeat(16380));assert.equal(quoted(),'addition');
 editor('x'.repeat(8190));preview('y'.repeat(8192));apply();assert.equal(Buffer.byteLength(ids['wc-prompt'].value),16384);noWrites();
}
async function unicodeClip(){
 records=[{...turn,text:'界🙂'.repeat(2300),text_truncated:true}];await observe();const value=prepare();
 assert(Buffer.byteLength(value)<=8192);assert(!value.includes('\ufffd'));assert.equal(field(value,'source_text_truncated'),true);
 assert.equal(field(value,'local_excerpt_truncated'),true);
 assert(value.includes(sessionId)&&value.includes(jobId)&&value.includes(turn.turn_id));
 assert(!value.includes(records[0].text));assert(value.includes('界🙂'));noWrites();
}
async function literal(){
 records=[{...turn,text:'<img src=https://probe.invalid/reply>\n<script>execute()</script>\nVERDICT: PASS - proposed'}];await observe();
 const value=prepare();assert.equal(field(value,'reply_excerpt'),records[0].text);assert(!ids['wc-prompt'].value);assert(!context.replyExecuted);noWrites();
}
async function unsafeSource(){
 editor('retain original');await ready(file('retain file preview'));
 for(const bad of ['a\u0000b','a\u202eb','a\ufeffreply']){records=[{...turn,text:bad}];await observe();
  const value=buttons()[0];if(value)value.click();assert.equal(ids['wc-prompt'].value,'retain original');assert.equal(quoted(),'retain file preview');}
 records=[{...turn,text:'a\r\nb\rc'}];await observe();prepare();const excerpt=field(quoted(),'reply_excerpt');
 if(excerpt!==records[0].text){assert.equal(excerpt,'a\nb\nc');assert(ids['wc-draft-note'].textContent.includes('LF'));}noWrites();
}
async function unsafeEdit(){
 editor('retain original');prepare();
 for(const bad of ['\ud800','a\u0000b','a\u202eb','\ufeffedited']){preview(bad);apply();assert.equal(ids['wc-prompt'].value,'retain original');assert.equal(quoted(),bad);}noWrites();
}
async function credential(){
 editor('retain original');prepare();preview('synthetic-local-token');apply();assert.equal(ids['wc-prompt'].value,'retain original');assert.equal(quoted(),'synthetic-local-token');
 ids['wc-draft-discard'].click();await ready(file('safe file preview'));
 records=[{...turn,text:'output synthetic-local-token'}];await observe();const value=buttons()[0];if(value)value.click();
 assert(!quoted().includes('output synthetic-local-token'));noWrites();
}
async function refreshCase(){
 prepare();preview('edited through refresh');ids['wc-draft-preview'].focus();heldContext=[];evaluate("workspaceControl.host('tasks')");await until(()=>heldContext.length===1);
 assert(ids['wc-draft-apply'].disabled);assert.equal(quoted(),'edited through refresh');assert.equal(document.activeElement,ids['wc-draft-preview']);
 const release=heldContext[0];heldContext=null;release();await until(()=>!ids['wc-draft-apply'].disabled);
 assert.equal(quoted(),'edited through refresh');assert.equal(document.activeElement,ids['wc-draft-preview']);noWrites();
}
async function replyChanges(){
 for(const changed of [{text:'different'},{status:'failed'},{reason:'new reason'},{text_truncated:true}]){
  records=[{...turn}];await observe();const staleButton=button();prepare();preview('edited preview');records=[{...turn,...changed}];await observe();
  assert(ids['wc-draft-preview-box'].hidden);staleButton.emit('click');assert(ids['wc-draft-preview-box'].hidden);}
 records=[{...turn},{...turn}];await observe();for(const value of buttons())value.emit('click');assert(ids['wc-draft-preview-box'].hidden);noWrites();
}
async function windowDrop(){prepare();records=[];await observe();assert(ids['wc-draft-preview-box'].hidden);noWrites();}
async function stale(kind){
 const staleButton=button();prepare();preview('private old preview');
 if(kind==='session'){await select(secondSession);}
 else if(kind==='epoch'){epoch='context-'+'b'.repeat(32);await observe();await observe();await select();}
 else if(kind==='source'){ids.source.value='src-'+'b'.repeat(24);evaluate("workspaceControl.host('scope')");await pause();}
 else{evaluate("token='new-synthetic-token'; workspaceControl.host('credential')");await observe();await select();}
 assert(ids['wc-draft-preview-box'].hidden);staleButton.emit('click');assert(ids['wc-draft-preview-box'].hidden);noWrites();
}
async function hidden(){prepare();document.visibilityState='hidden';document.hidden=true;emit(documentEvents,'visibilitychange');assert(ids['wc-draft-preview-box'].hidden);noWrites();}
async function pagehide(){prepare();emit(windowEvents,'pagehide');assert(ids['wc-draft-preview-box'].hidden);noWrites();}
async function readFailure(){prepare();context.fetch=async()=>{throw Error('synthetic read failure');};await observe();assert(ids['wc-draft-preview-box'].hidden);noWrites();}
async function invalidSourceEncoding(value='\ud800'){editor('retain main');prepare();records=[{...turn,text:value}];await observe();
 assert(ids['wc-draft-preview-box'].hidden);assert.equal(ids['wc-prompt'].value,'retain main');
 assert(ids['wc-problem'].textContent.includes('编码'));assert.equal(buttons().length,0);noWrites();}
async function unknown(){
 const staleButton=button();prepare();editor('original unknown body');dropSend=true;ids['wc-send-form'].emit('submit');await until(()=>!ids['wc-lookup'].disabled);
 const original=ids['wc-retained-body'].textContent,sent=requests.find(row=>row.method==='POST');
 staleButton.emit('click');apply();assert(ids['wc-draft-preview-box'].hidden);assert.equal(ids['wc-retained-body'].textContent,original);
 assert.equal(sendCount,1);assert.equal(JSON.parse(original).body.prompt,'original unknown body');
 assert.equal(JSON.parse(original).request_id,sent.headers['Idempotency-Key']);
}
async function fileInterop(){
 prepare();await ready(file('file takes explicit preview ownership'));assert.equal(quoted(),'file takes explicit preview ownership');
 assert.equal(ids['wc-draft-preview-caption'].textContent,'导入草稿预览（可编辑）');prepare();
 assert.equal(ids['wc-draft-preview-caption'].textContent,'后续指令预览（可编辑）');ids['wc-draft-discard'].click();assert(ids['wc-draft-preview-box'].hidden);assert.equal(ids['wc-prompt'].value,'');noWrites();
}
async function pendingFile(){
 const staleButton=button(),selected=file('late file',{late:true});choose(selected);await until(()=>selected.reads===1);
 staleButton.emit('click');assert(ids['wc-draft-preview-box'].hidden);selected.release();await pause();
 ids['wc-draft-discard'].click();assert(ids['wc-draft-preview-box'].hidden);noWrites();
}
async function closeConsent(){
 editor('draft');prepare();ids['wc-confirm-close'].checked=true;ids['wc-confirm-close'].emit('change');ids['wc-discard-draft'].checked=true;ids['wc-discard-draft'].emit('change');
 assert(!ids['wc-close'].disabled);preview('reviewed follow-up');apply();assert(ids['wc-close'].disabled);assert(!ids['wc-confirm-close'].checked&&!ids['wc-discard-draft'].checked);noWrites();
}
async function explicitSend(){prepare();preview('explicit reviewed instruction');apply();noWrites();ids['wc-send-form'].emit('submit');await until(()=>sendCount===1);await pause();
 assert.equal(sendCount,1);assert.equal(JSON.parse(requests.find(row=>row.method==='POST').body).prompt,'explicit reviewed instruction');}
async function main(){
 await refresh();await select();await until(()=>!ids['wc-refresh'].disabled);
 const cases={quote,eligibility,latest_append:latestAppend,addition_limit:additionLimit,total_limit:totalLimit,unicode_clip:unicodeClip,literal,
  unsafe_source:unsafeSource,unsafe_edit:unsafeEdit,credential,refresh:refreshCase,reply_changes:replyChanges,window_drop:windowDrop,
  hidden,pagehide,read_failure:readFailure,invalid_source_encoding:invalidSourceEncoding,leading_bom_source:()=>invalidSourceEncoding('\ufeffreply'),unknown,file_interop:fileInterop,
  pending_file:pendingFile,close_consent:closeConsent,explicit_send:explicitSend};
 if(input.mode.startsWith('stale_'))await stale(input.mode.slice(6));else await cases[input.mode]();
 assert(!requests.some(row=>row.path.includes('synthetic-local-token')));
 console.log(JSON.stringify({result:'passed',model_only:true,tokens_in_urls:false,mode:input.mode}));
}
main().catch(error=>{console.error(error.stack);process.exitCode=1;});
