const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {JSDOM}=require('jsdom');
const web=path.join(__dirname,'../../app/product/web');
const dom=new JSDOM(fs.readFileSync(path.join(web,'workspace.html'),'utf8'),{url:'https://learntrack.example.invalid/workspace.html?mode=register',runScripts:'outside-only'});
const w=dom.window; let registered, signed=false;
w.HTMLElement.prototype.scrollIntoView=function(){};
w.fetch=async(url,opts={})=>{
  const route=url.replace('/api/v1','');
  if(route==='/auth/me')return {ok:false,json:async()=>({detail:'Sign in first'})};
  if(route==='/auth/register'){registered=JSON.parse(opts.body);return {ok:true,json:async()=>({role:'STUDENT',is_tester:true})}}
  if(route==='/auth/login'){signed=true;return {ok:true,json:async()=>({role:'STUDENT',is_tester:true,email:'tester@example.invalid'})}}
  if(route==='/sessions')return {ok:true,json:async()=>[]};
  if(route==='/profile')return {ok:true,json:async()=>({programming_language_pref:'Java'})};
  if(route==='/access')return {ok:true,json:async()=>({tier:'TESTER',limit:null,used:0,remaining:null,unlimited:true,enabled:true})};
  throw Error('Unexpected '+route);
};
let errors=[];w.addEventListener('error',e=>errors.push(e.message));
w.eval(fs.readFileSync(path.join(web,'app.js'),'utf8'));
const nap=()=>new Promise(r=>setTimeout(r,15));
async function until(fn){for(let i=0;i<100;i++){if(fn())return;await nap()}throw Error('DOM timeout: '+w.document.body.textContent.slice(0,500))}
(async()=>{
  await until(()=>w.document.querySelector('input[placeholder="LT-…"]'));
  w.document.querySelector('input[type=email]').value='tester@example.invalid';
  w.document.querySelector('input[type=password]').value='safe-test-password';
  w.document.querySelector('input[placeholder="LT-…"]').value='LT-'+'A'.repeat(32);
  w.document.querySelector('input[type=checkbox]').checked=true;
  w.document.querySelector('form').dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
  await until(()=>w.document.body.textContent.includes('Unlimited account allowance'));
  assert(signed);
  assert.equal(registered.tester_code,'LT-'+'A'.repeat(32));
  assert.equal(registered.accept_pilot_notice,true);
  assert.deepEqual(errors,[]);
  console.log('PASS: public registration submits tester code and notice; tester access renders with no account limit');
  dom.window.close();
})().catch(e=>{console.error(e);dom.window.close();process.exitCode=1});
