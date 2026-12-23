// Optional DOM-only browser-logic smoke test with test fixture API responses.
// Run from project root with jsdom installed in NODE_PATH; no actual model or DB calls.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {JSDOM}=require('jsdom');
const web=path.join(__dirname,'../../app/product/web');
const dom=new JSDOM(fs.readFileSync(path.join(web,'workspace.html'),'utf8'),{url:'http://localhost:8080',runScripts:'outside-only'});
const w=dom.window;
w.HTMLElement.prototype.scrollIntoView=function(){};
let profile={programming_language_pref:null,language_pref:null,explanation_depth_pref:null,programming_languages:['Java','Python'],explanation_depths:['beginner'],recent_topics:['DSA:D01'],suggested_programming_language:'Java'};
let calls=[];
const before={state:{concepts:[{concept_id:'DSA:D01',name:'Arrays',mastery:'UNKNOWN',evidence_sufficiency:'NONE',conflict:false}],misconceptions:[]}};
const after={state:{concepts:[{concept_id:'DSA:D01',name:'Arrays',mastery:'DEVELOPING',evidence_sufficiency:'LIMITED',conflict:false}],misconceptions:[]}};
const detail={message:{seq:1,id:'m1',content:'I explained arrays.'},status:'COMPLETED',note:'Recorded trace',events:[
  {stage:'profile',status:'DONE',at:new Date().toISOString(),details:{current:{programming_language_pref:'Java'}}},
  {stage:'state',status:'DONE',at:new Date().toISOString(),details:{before,after}},
  {stage:'retrieval',status:'DONE',at:new Date().toISOString(),details:{continuity:{}}},
  {stage:'strategy',status:'DONE',at:new Date().toISOString(),details:{decision:{strategy:'GUIDED_PRACTICE',rationale:'Partial mastery',rule:7}}},
  {stage:'context',status:'DONE',at:new Date().toISOString(),details:{prompt:{user:'Exact transformed prompt with Java',system:'System prompt'}}}
],state_history:[],misconception_history:[],evidence:[{concept_id:'DSA:D01',evidence_type:'P',accepted:true,eligible:true,source_quote:'I explained arrays.',reason:'fixture'}],calls:[{purpose:'ANALYZER',requested_model:'fixture',finish_reason:'STOP',parsed_output:{target_concept_ids:['D01']}}]};
const turns=[{message_id:'m1',sequence:1,text:'I explained arrays.',status:'COMPLETED'}];
w.fetch=async (url,opts={})=>{
  calls.push([url,opts.method||'GET']);
  const route=url.replace('/api/v1',''); let ret;
  if(route==='/auth/me')ret={email:'test@example.invalid',role:'STUDENT'};
  else if(route==='/access')ret={tier:'STANDARD',limit:10,used:1,remaining:9,unlimited:false,enabled:true};
  else if(route==='/sessions')ret=[{id:'s1',title:'Arrays'}];
  else if(route==='/profile'){
    if(opts.method==='PATCH'){profile={...profile,...JSON.parse(opts.body)};ret=profile}else ret=profile;
  }else if(route==='/sessions/s1/messages')ret=[{id:'m1',role:'student',content:'I explained arrays.',seq:1},{id:'m2',role:'assistant',content:'Try traversal.',seq:2}];
  else if(route==='/sessions/s1/pipeline')ret=turns;
  else if(route==='/sessions/s1/pipeline/m1')ret=detail;
  else throw Error('Unexpected API '+route);
  return {ok:true,json:async()=>ret};
};
let errors=[];
w.addEventListener('error',e=>errors.push(e.message));
w.eval(fs.readFileSync(path.join(web,'app.js'),'utf8'));
const nap=()=>new Promise(r=>setTimeout(r,15));
async function until(fn){for(let i=0;i<100;i++){if(fn())return;await nap()}throw Error('DOM timeout: '+w.document.body.textContent.slice(0,500))}
const findButton=t=>[...w.document.querySelectorAll('button')].find(b=>b.textContent===t);
(async()=>{
  await until(()=>findButton('Inspect turn'));
  assert.match(w.document.body.textContent,/Earlier declaration: Java/);
  assert.match(w.document.body.textContent,/9 of 10 tutoring messages remaining/);
  findButton('Inspect turn').click();
  await until(()=>w.document.body.textContent.includes('Exact transformed prompt with Java'));
  assert.match(w.document.body.textContent,/Learner state · before and after/);
  assert.match(w.document.body.textContent,/DEVELOPING/);
  assert.match(w.document.body.textContent,/Partial mastery/);
  assert.match(w.document.body.textContent,/I explained arrays/);
  findButton('Learner profile').click();
  await until(()=>findButton('Use Java'));
  findButton('Use Java').click();
  const form=w.document.querySelector('#app form');
  form.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
  await until(()=>profile.programming_language_pref==='Java');
  // Wait for the asynchronous save/render to complete before closing the DOM.
  await until(()=>w.document.querySelector('#app form select')?.value==='Java');
  await nap();
  assert(calls.some(([u,m])=>u==='/api/v1/profile'&&m==='PATCH'));
  assert.deepEqual(errors,[]);
  console.log('PASS: tutor workspace, RC2 preference recovery, profile save, pipeline navigation, state delta, evidence, strategy and prompt rendering');
  dom.window.close();
})().catch(e=>{console.error(e);dom.window.close();process.exitCode=1});
