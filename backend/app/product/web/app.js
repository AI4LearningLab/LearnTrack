'use strict';
// All dynamic text is inserted with textContent or escaped. No model output is trusted HTML.
const root=document.querySelector('#app'), account=document.querySelector('#account');
let user=null, page='chat', current=null, busy=false, noticeTimer, generation=0, pipelineTurn=null;
const E=(tag,props={},...children)=>{const n=document.createElement(tag);for(const [k,v] of Object.entries(props)){if(k==='class')n.className=v;else if(k.startsWith('on'))n.addEventListener(k.slice(2),v);else if(k==='text')n.textContent=v??'';else if(v!==undefined&&v!==null)n.setAttribute(k,v)}for(const c of children.flat()){if(c!==null&&c!==undefined)n.append(c instanceof Node?c:document.createTextNode(String(c)))}return n};
const B=(text,fn,cls='')=>E('button',{type:'button',class:cls,onclick:fn},text), P=(...c)=>E('section',{class:'panel'},...c), title=(t,d)=>E('div',{},E('div',{class:'eyebrow'},'LearnTrack'),E('h1',{},t),E('p',{class:'muted'},d));
const badge=s=>E('span',{class:'badge '+String(s).replace(/[^a-zA-Z_]/g,'')},s), json=o=>E('pre',{class:'json'},JSON.stringify(o,null,2));
function tell(s,err=false){const n=document.querySelector('#notice');n.textContent=s;n.className='show'+(err?' error':'');clearTimeout(noticeTimer);noticeTimer=setTimeout(()=>n.className='',8000)}
async function api(path,method='GET',body,raw=false){const r=await fetch('/api/v1'+path,{method,headers:{'X-LearnTrack-Request':'1',...(body!==undefined?{'Content-Type':'application/json'}:{})},...(body!==undefined?{body:JSON.stringify(body)}:{})});if(!r.ok){let m;try{const j=await r.json();m=typeof j.detail==='string'?j.detail:JSON.stringify(j.detail??j)}catch{m=r.statusText}throw Error(m||`HTTP ${r.status}`)}return raw?r.blob():r.json()}
async function action(fn){try{await fn()}catch(e){tell(e.message,true)}}
function download(blob,name){const url=URL.createObjectURL(blob),a=E('a',{href:url,download:name});a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
function input(label,type='text',value=''){const x=E('input',{type,value,required:''});return [E('label',{},label,x),x]}
function select(label,opts){const x=E('select',{},opts.map(([v,t])=>E('option',{value:v},t)));return [E('label',{},label,x),x]}
function table(headers,rows){return E('div',{class:'scroll'},E('table',{},E('thead',{},E('tr',{},headers.map(h=>E('th',{},h)))),E('tbody',{},rows.map(r=>E('tr',{},r.map(c=>E('td',{},c)))))))}
function showAuth(mode=new URLSearchParams(location.search).get('mode')==='register'?'register':'login'){
  generation++;account.replaceChildren(E('a',{href:'/',class:'back-home'},'Return to research site'));
  const registering=mode==='register';
  const [em,e]=input('Email','email'),[pw,p]=input('Password','password');
  e.autocomplete='email';p.autocomplete=registering?'new-password':'current-password';
  if(registering)p.minLength=12;
  const code=E('input',{type:'text',maxlength:'100',placeholder:'LT-…',autocomplete:'off'});
  const acknowledged=E('input',{type:'checkbox',required:''});
  const form=E('form',{onsubmit:ev=>{ev.preventDefault();action(async()=>{
    if(registering){
      await api('/auth/register','POST',{email:e.value,password:p.value,tester_code:code.value.trim()||null,accept_pilot_notice:acknowledged.checked});
      tell('Account created. Signing in…');
    }
    user=await api('/auth/login','POST',{email:e.value,password:p.value});
    page=user.role==='STUDENT'?'chat':user.role==='REVIEWER'?'reviewer':'research';
    history.replaceState(null,'','/workspace.html');render();
  })}},em,pw,registering?E('label',{},'Tester code (optional)',code):null,
  registering?E('p',{class:'muted'},'Standard accounts: 10 tutoring messages. Invited testers: unlimited account allowance.'):null,
  registering?E('label',{class:'consent'},acknowledged,E('span',{},'I have read the ',E('a',{href:'/privacy.html',target:'_blank',rel:'noopener noreferrer'},'pilot privacy and usage notice'),'.')):null,
  E('button',{class:'primary',type:'submit'},registering?'Create account':'Sign in'));
  root.replaceChildren(E('div',{class:'auth'},P(E('div',{class:'eyebrow'},'LearnTrack research pilot'),
    E('h1',{},registering?'Create your account':'Welcome back'),E('p',{class:'muted'},registering?'Start learning Data Structures and Algorithms.':'Sign in to continue your learning sessions.'),form,
    B(registering?'Already registered? Sign in':'New here? Create an account',()=>showAuth(registering?'login':'register')),
    E('p',{},E('a',{href:'/'},'Learn about the research')))));
}
function render(){const token=++generation;if(!user)return showAuth();account.replaceChildren(E('span',{},user.email+' · '+(user.role==='STUDENT'?(user.is_tester?'TESTER':'STANDARD'):user.role)),B('Sign out',()=>action(async()=>{if(busy){tell('Wait for the current tutoring request.');return}await api('/auth/logout','POST');user=null;current=null;pipelineTurn=null;showAuth()})));const pages=user.role==='STUDENT'?[['chat','Tutor workspace'],['progress','Learner state'],['profile','Learner profile'],['pipeline','Pipeline inspector'],['graph','Concept graph'],['evidence','Learning evidence']]:user.role==='REVIEWER'?[['reviewer','Review instructions']]:[['research','Research laboratory'],['scenarios','Scenario catalogue'],['annotations','Annotations & ratings'],['graph','Concept graph'],...(user.role==='ADMIN'?[['admin','Accounts']]:[])];const content=E('div',{},E('p',{},'Loading…'));root.replaceChildren(E('div',{class:'layout'},E('aside',{class:'side'},P(E('div',{class:'eyebrow'},user.role==='STUDENT'?'Student workspace':'Research workspace'),pages.map(([k,t])=>B(t,()=>{if(busy){tell('Wait for the current tutoring request.');return}page=k;render()},'navbutton '+(page===k?'active':''))))),content));const handlers={chat:chatPage,progress:progressPage,profile:profilePage,pipeline:pipelinePage,graph:graphPage,evidence:evidencePage,research:researchPage,scenarios:scenarioPage,annotations:annotationPage,admin:adminPage,reviewer:reviewerPage};(handlers[page]||researchPage)(content,token).catch(e=>{if(token===generation)content.replaceChildren(P(E('h2',{},'Unable to load'),E('p',{class:'errorText'},e.message),B('Retry',render)))})}
function bubble(m){const body=E('div');const parts=m.content.split(/```/);parts.forEach((part,i)=>{if(i%2){const idx=part.indexOf('\n');body.append(E('pre',{},E('code',{},idx>=0?part.slice(idx+1):part)))}else body.append(E('div',{},part))});return E('article',{class:'bubble '+m.role},E('small',{},m.role==='student'?'You':'LearnTrack'),body)}
const STAGES = [
  ['request','Request'],['setup','Provider setup'],['profile','Profile & prior state'],['analysis','Evidence analyzer'],
  ['gate','Evidence gate'],['state','Learner-state update'],['retrieval','Context retrieval'],
  ['prerequisites','Prerequisite reasoning'],['strategy','Teaching strategy'],
  ['context','Prompt transformation'],['tutor','Tutor model'],['response','Saved response']
];
function stageSummary(data){
  const events=data?.events??[], latest=new Map(events.map(e=>[e.stage,e]));
  return E('div',{class:'pipeline-stages'},STAGES.map(([k,label])=>{
    const e=latest.get(k),status=e?.status??'PENDING',stageEvents=events.filter(x=>x.stage===k);
    const lastRunning=stageEvents.slice(0,-1).reverse().find(x=>x.status==='RUNNING');
    const elapsed=e&&lastRunning&&status!=='RUNNING'?Math.max(0,new Date(e.at)-new Date(lastRunning.at)):null;
    return E('div',{class:'stage-row'},E('span',{},label),E('span',{class:'row'},elapsed!==null?E('small',{},(elapsed/1000).toFixed(2)+'s'):null,badge(status)))
  }));
}
function debugTurn(mid,sid){
  if(busy){tell('Wait for the current tutoring request.');return}
  current=sid;pipelineTurn=mid;page='pipeline';render();
}
async function chatPage(el,token){
  const [sessions,profile,access]=await Promise.all([api('/sessions'),api('/profile'),api('/access')]);
  if(token!==generation)return;
  if(!current||!sessions.some(x=>x.id===current))current=sessions[0]?.id??null;
  const quotaPanel=P(E('h2',{},'Your access'),badge(access.tier),E('p',{},access.unlimited?'Unlimited account allowance':access.remaining+' of '+access.limit+' tutoring messages remaining'),access.unlimited?E('small',{},'Shared usage and provider safeguards apply.'):E('small',{},'Learner state reports and dashboards are free.'));
  const list=P(E('h2',{},'Learning sessions'),B('+ New session',()=>action(async()=>{
    if(busy)return;const name=prompt('Session title','DSA study session');if(!name)return;
    const s=await api('/sessions','POST',{title:name});current=s.id;pipelineTurn=null;render()
  }),'primary'),sessions.map(s=>B(s.title||'Untitled',()=>{if(!busy){current=s.id;pipelineTurn=null;render()}},'session '+(s.id===current?'selected':''))));
  if(!current){el.replaceChildren(title('Tutor workspace','Create a session to start learning.'),quotaPanel,list);return}
  const sid=current,[msgs,turns]=await Promise.all([api('/sessions/'+sid+'/messages'),api('/sessions/'+sid+'/pipeline')]);
  if(token!==generation)return;
  const chat=E('div',{class:'chat'},msgs.map(m=>{
    const node=bubble(m);
    if(m.role==='student')node.append(B('Inspect turn',()=>debugTurn(m.id,sid),'inspect-link'));
    return node;
  }));
  if(!msgs.length)chat.append(E('p',{class:'muted'},'Ask a DSA question, explain your reasoning, or try tracing an algorithm.'));
  const area=E('textarea',{placeholder:'Ask about DSA or explain your solution…',maxlength:'16000',required:''});
  const [modeLabel,mode]=select('Task context',[['','Not specified'],['practice','Independent practice'],['verified_assessment','Assessed work']]);
  const liveStatus=E('div',{},turns.length?E('p',{class:'muted'},'Latest turn: '+turns[0].status):E('p',{class:'muted'},'No turns recorded.'));
  const pipelinePanel=P(E('h2',{},'Live pipeline'),E('p',{class:'muted'},'Recorded processing stages for this session.'),liveStatus,
      B('Open pipeline inspector',()=>debugTurn(turns[0]?.message_id??null,sid)));
  async function runRequest(path,body,requestId,mid){
    let timer,loading=false;
    const poll=async()=>{
      if(loading||token!==generation)return;loading=true;
      try{
        const list=await api('/sessions/'+sid+'/pipeline');
        const turn=list.find(t=>mid?t.message_id===mid:t.client_request_id===requestId);
        if(!turn)return;
        const d=await api('/sessions/'+sid+'/pipeline/'+turn.message_id);
        if(token!==generation)return;
        liveStatus.replaceChildren(E('div',{class:'row'},badge(d.status),E('small',{},'Updated '+(d.updated_at?new Date(d.updated_at).toLocaleTimeString():'—'))),stageSummary(d));
      }catch(e){if(token===generation)liveStatus.replaceChildren(E('p',{class:'errorText'},'Trace unavailable: '+e.message))}
      finally{loading=false}
    };
    liveStatus.replaceChildren(E('p',{class:'muted'},'Waiting for the server to record the request…'));
    timer=setInterval(poll,1100);
    try{
      const out=await api(path,'POST',body);
      if(out.status!=='OK')tell('Turn status: '+out.status+'. Inspect the pipeline or retry.',true);
      else if(out.fallbacks?.length)tell('Tutor answered with fallback: '+out.fallbacks.join(', '));
      else tell('Response saved. Inspect the turn to see learner-state and prompt details.');
    }finally{clearInterval(timer);busy=false;render()}
  }
  let submit;
  const form=E('form',{onsubmit:ev=>{
    ev.preventDefault();if(busy||!area.value.trim())return;
    const text=area.value,requestId=crypto.randomUUID();busy=true;submit.disabled=true;submit.textContent='Processing…';
    action(()=>runRequest('/sessions/'+sid+'/chat',{text,client_request_id:requestId,assessment_mode:mode.value||null},requestId,null));
  }},modeLabel,E('label',{},'Your message',area),submit=E('button',{class:'primary',type:'submit'},'Send message'));
  const last=msgs.at(-1);
  const retry=last?.role==='student'?B('Retry unanswered message',()=>action(async()=>{
    if(busy)return;busy=true;submit.disabled=true;await runRequest('/sessions/'+sid+'/retry',{message_id:last.id,assessment_mode:mode.value||null},null,last.id)
  })):null;
  el.replaceChildren(title('Tutor workspace','Persistent learning sessions with evidence-based personalization.'),access.remaining===0?E('p',{class:'callout'},'Trial allowance used. You can still browse your learner state and request a stored progress report.'):null,E('div',{class:'split'},
    P(E('div',{class:'row'},E('h2',{},sessions.find(x=>x.id===sid)?.title||'Session'),B('Rename',()=>action(async()=>{
      if(busy)return;const t=prompt('New title');if(t){await api('/sessions/'+sid,'PATCH',{title:t});render()}
    }))),chat,retry,form),
    E('div',{},quotaPanel,list,P(E('h2',{},'Learner profile'),E('p',{},'Programming language: '+(profile.programming_language_pref||'Not set')),
      profile.suggested_programming_language?E('p',{class:'muted'},'Earlier declaration: '+profile.suggested_programming_language+'. Confirm it in your profile.'):null,
      B('Edit preferences',()=>{if(!busy){page='profile';render()}})),pipelinePanel)));
  chat.scrollTop=chat.scrollHeight;
  if(turns.length){api('/sessions/'+sid+'/pipeline/'+turns[0].message_id).then(d=>{
    if(token===generation&&!busy)liveStatus.replaceChildren(badge(d.status),stageSummary(d))
  }).catch(()=>{})}
}
async function profilePage(el,token){
  const p=await api('/profile');if(token!==generation)return;
  const [langLabel,lang]=select('Programming language',[['','Not set'],...p.programming_languages.map(x=>[x,x])]);lang.value=p.programming_language_pref||'';
  const [depthLabel,depth]=select('Explanation depth',[['','Not set'],...p.explanation_depths.map(x=>[x,x[0].toUpperCase()+x.slice(1)])]);depth.value=p.explanation_depth_pref||'';
  const explanation=E('input',{type:'text',maxlength:16,value:p.language_pref||'',placeholder:'English, Sinhala…'});
  const form=E('form',{onsubmit:ev=>{ev.preventDefault();action(async()=>{
    await api('/profile','PATCH',{programming_language_pref:lang.value||null,language_pref:explanation.value.trim()||null,explanation_depth_pref:depth.value||null});
    tell('Preferences saved across sessions.');render()
  })}},langLabel,E('label',{},'Explanation language',explanation),depthLabel,E('button',{type:'submit',class:'primary'},'Save preferences'));
  el.replaceChildren(title('Learner profile','Preferences are separate from concept knowledge and do not affect mastery.'),
    P(E('h2',{},'Teaching preferences'),p.suggested_programming_language?E('div',{class:'callout'},E('p',{},'An earlier message suggests '+p.suggested_programming_language+'. Confirm only if you want this saved.'),B('Use '+p.suggested_programming_language,()=>{lang.value=p.suggested_programming_language})):null,form),
    P(E('h2',{},'Recently discussed concepts'),p.recent_topics.length?E('div',{class:'row'},p.recent_topics.map(badge)):E('p',{class:'muted'},'No recent topics recorded yet.')),
    P(E('h2',{},'Your stored knowledge'),B('View learner state',()=>{page='progress';render()},'primary')));
}
function detailBox(label,value,open=false){const d=E('details',{},E('summary',{},label),typeof value==='string'?E('pre',{class:'json'},value):json(value));if(open)d.open=true;return d}
function stateDelta(before,after){
  if(!before?.state||!after?.state)return E('p',{class:'muted'},'No recorded before/after snapshot for this stage.');
  const b=new Map((before.state.concepts||[]).map(c=>[c.concept_id,c])),a=after.state.concepts||[];
  const changed=a.filter(c=>JSON.stringify(b.get(c.concept_id))!==JSON.stringify(c));
  const beforeMis=before.authoritative_misconception_rows??before.state.misconceptions,afterMis=after.authoritative_misconception_rows??after.state.misconceptions;
  const misChanged=JSON.stringify(beforeMis)!==JSON.stringify(afterMis);
  return E('div',{},changed.length?table(['Concept','Before','After','Evidence','Conflict'],changed.map(c=>[
    c.name,badge(b.get(c.concept_id)?.mastery||'UNKNOWN'),badge(c.mastery),c.evidence_sufficiency,c.conflict?'Yes':'No'])):E('p',{class:'muted'},'No concept state changed.'),
    misChanged?detailBox('Misconception changes',{before:beforeMis,after:afterMis},true):null,
    detailBox('Complete state before',before),detailBox('Complete state after',after));
}
function renderTrace(d){
  const states=d.events.filter(e=>e.stage==='state'), lastState=[...states].reverse().find(e=>e.details?.before&&e.details?.after);
  const latest=new Map(d.events.map(e=>[e.stage,e]));
  const profile=latest.get('profile')?.details;
  const retrieval=latest.get('retrieval')?.details;
  const strategy=latest.get('strategy')?.details?.decision;
  const prompt=latest.get('context')?.details?.prompt;
  const gate=latest.get('gate')?.details;
  return E('div',{},
    P(E('div',{class:'row'},E('h2',{},'Turn '+d.message.seq),badge(d.status)),
      E('p',{class:'trace-message'},d.message.content),
      E('div',{class:'toolbar'},B('Export trace JSON',()=>download(new Blob([JSON.stringify(d,null,2)],{type:'application/json'}),'learntrack-turn-'+d.message.id+'.json'))),
      E('p',{class:'muted'},d.note),d.status==='RUNNING'?E('p',{class:'callout'},'This turn is still running or was interrupted. Last update: '+(d.updated_at?new Date(d.updated_at).toLocaleString():'unknown')):null,
      d.events.length?stageSummary(d):E('p',{class:'muted'},'Legacy turn: no RC3 stage journal. Existing model calls and evidence below remain available.')),
    P(E('h2',{},'Learner state · before and after'),lastState?stateDelta(lastState.details.before,lastState.details.after):E('p',{class:'muted'},'No historical snapshots recorded.'),
      profile?detailBox('Profile used / updated',profile):null,
      d.state_history.length?detailBox('Recorded state history',d.state_history):null,
      d.misconception_history.length?detailBox('Misconception history',d.misconception_history):null),
    P(E('h2',{},'Evidence analysis and gate'),
      gate?detailBox('Opportunity and gate decision',gate,true):null,
      d.evidence.length?table(['Concept','Type','Accepted','Eligible','Decisive','Student quote','Reason'],d.evidence.map(e=>[
        e.concept_id||'—',badge(e.evidence_type),e.accepted?'Yes':'No',e.eligible?'Yes':'No',e.is_decisive&&e.finalized&&!e.superseded_by?'Yes':'No',
        e.source_quote||'—',e.superseded_by?'Superseded':(e.rejection_reasons?.join(', ')||e.reason||'—')])):E('p',{class:'muted'},'No evidence rows recorded for this message.'),
      detailBox('Raw evidence records',d.evidence)),
    P(E('h2',{},'Retrieved context and strategy'),
      retrieval?detailBox('Target concepts, learner overview and continuity',retrieval,true):E('p',{class:'muted'},'See legacy model-call trace if available.'),
      latest.has('prerequisites')?detailBox('Prerequisite findings',latest.get('prerequisites').details):null,
      strategy?E('div',{class:'callout'},badge(strategy.strategy),E('p',{},strategy.rationale),E('small',{},'Rule '+strategy.rule)):null,
      prompt?detailBox('Exact transformed user prompt',prompt.user,true):null,
      prompt?detailBox('System instructions and prompt metadata',prompt):null),
    P(E('h2',{},'Model calls'),
      d.calls.length?d.calls.map(c=>detailBox(c.purpose+' · '+c.requested_model+' · '+(c.failed?'FAILED':c.finish_reason||'Recorded'),c)):E('p',{class:'muted'},'No provider call recorded for this turn.')),
    P(E('h2',{},'Stage event journal'),d.events.length?d.events.map(e=>detailBox(e.stage+' · '+e.status+' · '+new Date(e.at).toLocaleTimeString(),e.details)):E('p',{class:'muted'},'No events available.')));
}
async function pipelinePage(el,token){
  const sessions=await api('/sessions');if(token!==generation)return;
  if(!sessions.length){el.replaceChildren(title('Pipeline inspector','Create a learning session to inspect turns.'));return}
  if(!sessions.some(s=>s.id===current))current=sessions[0].id;
  const [sessionLabel,session]=select('Session',sessions.map(s=>[s.id,s.title||'Untitled']));session.value=current;
  session.addEventListener('change',()=>{current=session.value;pipelineTurn=null;render()});
  const turns=await api('/sessions/'+current+'/pipeline');if(token!==generation)return;
  if(!turns.some(t=>t.message_id===pipelineTurn))pipelineTurn=turns[0]?.message_id??null;
  const detail=E('div',{},E('p',{class:'muted'},'Select a student message to inspect its recorded stages.'));
  const open=async()=>{if(!pipelineTurn)return;const d=await api('/sessions/'+current+'/pipeline/'+pipelineTurn);if(token===generation)detail.replaceChildren(renderTrace(d))};
  const buttons=turns.map(t=>B('#'+t.sequence+' '+t.text+' · '+t.status,()=>{
    pipelineTurn=t.message_id;render()
  },'trace-turn '+(pipelineTurn===t.message_id?'selected':'')));
  el.replaceChildren(title('Pipeline inspector','Inspect only your own turns. Recorded steps, evidence, state changes and exact prompts.'),
    P(sessionLabel,E('div',{class:'toolbar'},B('Refresh',render),B('Back to tutor',()=>{page='chat';render()}))),
    E('div',{class:'pipeline-layout'},P(E('h2',{},'Student turns'),E('div',{class:'trace-list'},buttons.length?buttons:E('p',{class:'muted'},'No student messages.'))),detail));
  await open();
}
async function progressPage(el,token){const [g,st,mis]=await Promise.all([api('/graph'),api('/learner-state'),api('/misconceptions')]);if(token!==generation)return;const map=new Map(st.map(s=>[s.concept_id,s]));const counts=['UNKNOWN','NEEDS_SUPPORT','DEVELOPING','CONFIDENT'].map(k=>[k,g.concepts.filter(c=>(map.get(c.id)?.mastery??'UNKNOWN')===k).length]);const detail=E('div');el.replaceChildren(title('Learner state','These categories are evidence-based estimates, not grades or mastery percentages.'),P(E('div',{class:'grid'},counts.map(([k,n])=>E('div',{class:'metric'},badge(k),E('strong',{},n))))),P(E('h2',{},'Concept knowledge'),table(['Concept','Mastery','Evidence','Conflict',''],g.concepts.map(c=>{const s=map.get(c.id);return [c.name,badge(s?.mastery??'UNKNOWN'),s?.evidence_sufficiency??'NONE',s?.conflict?'Yes':'No',B('History',()=>action(async()=>{detail.replaceChildren(P(E('h2',{},c.name),json(await api('/learner-state/'+encodeURIComponent(c.id)+'/history'))));detail.scrollIntoView({behavior:'smooth'})}))]}))),detail,P(E('h2',{},'Misconception records'),mis.length?table(['Misconception','Status','Endorsements','Corrections'],mis.map(x=>[g.misconceptions.find(m=>m.id===x.misconception_id)?.claim||x.unclassified_description||x.misconception_id,badge(x.status),x.endorsement_streak,x.correction_streak])):E('p',{class:'muted'},'No misconceptions recorded.')))}
async function evidencePage(el,token){const rows=await api('/evidence');if(token!==generation)return;el.replaceChildren(title('Learning evidence','Latest 200 candidate observations, including rejected and superseded evidence.'),P(rows.length?table(['Concept','Evidence','Eligibility','Student quotation','Reason'],rows.map(r=>[r.concept_id??'Unmapped',badge(r.evidence_type),r.eligible?'Eligible':r.accepted?'Record only':'Rejected',r.source_quote??'—',E('details',{},E('summary',{},r.reason||'Details'),json(r))])):E('p',{class:'muted'},'No evidence yet. Start a tutoring session.')))}
async function graphPage(el,token){const g=await api('/graph');const st=user.role==='STUDENT'?await api('/learner-state'):[];if(token!==generation)return;const map=new Map(st.map(s=>[s.concept_id,s.mastery]));const levels=new Map(g.concepts.map(c=>[c.id,0]));for(let i=0;i<g.concepts.length;i++)for(const e of g.edges)levels.set(e.target,Math.max(levels.get(e.target)||0,(levels.get(e.source)||0)+1));const groups={};g.concepts.forEach(c=>(groups[levels.get(c.id)]??=[]).push(c));const cols=Object.keys(groups).length,positions=new Map(),w=cols*210+40,h=Math.max(...Object.values(groups).map(a=>a.length))*84+70;const ns='http://www.w3.org/2000/svg';function S(tag,attrs,text){const a=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,v])=>a.setAttribute(k,v));if(text)a.textContent=text;return a}const svg=S('svg',{viewBox:`0 0 ${w} ${h}`,role:'img','aria-label':'Directed prerequisite graph'});const defs=S('defs',{}),marker=S('marker',{id:'arrow',markerWidth:8,markerHeight:8,refX:7,refY:4,orient:'auto'});marker.append(S('path',{d:'M0 0L8 4L0 8Z',fill:'#8292a3'}));defs.append(marker);svg.append(defs);Object.entries(groups).forEach(([l,cs])=>cs.forEach((c,i)=>positions.set(c.id,[20+Number(l)*210,28+i*84])));for(const e of g.edges){const [x,y]=positions.get(e.source),[a,b]=positions.get(e.target);svg.append(S('path',{d:`M${x+175} ${y+26} C${x+195} ${y+26},${a-20} ${b+26},${a-3} ${b+26}`,fill:'none',stroke:'#8292a3','stroke-width':1.5,'marker-end':'url(#arrow)'}))}const detail=P(E('p',{class:'muted'},'Select a node to inspect its objective and prerequisite relationships.'));for(const c of g.concepts){const [x,y]=positions.get(c.id);const colors={CONFIDENT:'#d9f0e5',NEEDS_SUPPORT:'#fae4e1',DEVELOPING:'#fff0d1',UNKNOWN:'#e8edf2'};const k=map.get(c.id)||'UNKNOWN';const node=S('g',{class:'graph-node',tabindex:0,role:'button','aria-label':c.name});node.append(S('rect',{x,y,width:175,height:52,rx:7,fill:colors[k],stroke:'#8292a3'}),S('text',{x:x+9,y:y+19,'font-size':11,fill:'#17283d'},c.name.length>27?c.name.slice(0,25)+'…':c.name),S('text',{x:x+9,y:y+37,'font-size':10,fill:'#586b80'},c.local_id+' · '+k));const open=()=>detail.replaceChildren(E('h2',{},c.name),E('p',{},c.learning_objective),E('h3',{},'Direct prerequisites'),...g.edges.filter(e=>e.target===c.id).map(e=>E('p',{},g.concepts.find(a=>a.id===e.source)?.name+' — '+e.reason)),E('h3',{},'Candidate misconceptions'),...g.misconceptions.filter(m=>m.concept_id===c.id).map(m=>E('p',{},m.claim+' → '+m.correction)));node.addEventListener('click',open);node.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();open()}});svg.append(node)}el.replaceChildren(title('DSA concept graph','Arrows point from a prerequisite to a dependent concept. Educational review is still pending.'),P(E('div',{class:'graph'},svg)),detail)}
async function researchPage(el,token){const [runs,settings]=await Promise.all([api('/research/experiments'),api('/research/settings')]);if(token!==generation)return;const details=E('div');const planEditor=E('textarea',{rows:12},JSON.stringify({name:'local-development',dataset_name:'learntrack-v1',dataset_version:'1.0',split:'development',scenario_ids:['D01'],conditions:['B1','B2','B3'],context_version:'composer-evidence-v2',repetitions:1,analyzer:settings.analyzer,tutor:settings.tutor,policy_version:'v1'},null,2));const inspect=async id=>{const d=await api('/research/experiments/'+id);const stat=await api('/research/experiments/'+id+'/statistics');const job=await api('/research/experiments/'+id+'/job');details.replaceChildren(P(E('h2',{},d.run.name),badge(d.run.status),E('p',{},'Run ID: '+id),E('details',{},E('summary',{},'Cost estimate and frozen configuration'),json(d.run)),B('Confirm exact estimate',()=>action(async()=>{if(!confirm('Confirm the stored cost estimate? No AI calls are made by this action.'))return;const x=await api(`/research/experiments/${id}/confirm`,'POST',{estimate_sha256:d.run.cost_estimate_sha256,note:'Reviewed and approved from research workspace'});tell('Confirmed. Start the approved development run when ready.');inspect(id)}),'primary'),E('p',{},'Worker status: '+job.status+(job.error?' — '+job.error:'')),B('Start / resume development run',()=>action(async()=>{if(!confirm('Start this approved experiment? Real API calls will be made.'))return;await api(`/research/experiments/${id}/start`,'POST');await inspect(id)}),'primary'),B('Stop after current item',()=>action(async()=>{await api(`/research/experiments/${id}/cancel`,'POST');await inspect(id)})),B('Refresh run',()=>action(()=>inspect(id))),B('Export run JSON',()=>download(new Blob([JSON.stringify(d,null,2)],{type:'application/json'}),'run-'+id+'.json')),B('Export full pipeline diagnostics',()=>action(async()=>{const trace=await api('/research/experiments/'+id+'/diagnostics');download(new Blob([JSON.stringify(trace,null,2)],{type:'application/json'}),'diagnostics-'+id+'.json')})),E('h3',{},'Actual response items'),table(['Scenario','Condition','Repetition','Status','Output'],d.items.map(i=>[i.scenario_id,i.condition,i.repetition,badge(i.status),E('details',{},E('summary',{},'Inspect'),json(i.output??i.error))])),E('h3',{},'Primary paired analysis'),json(stat)));details.scrollIntoView({behavior:'smooth'})};el.replaceChildren(title('Research laboratory','Plan development experiments, inspect stored results and evaluate paired human ratings.'),P(E('div',{class:'grid'},E('div',{class:'metric'},'Stored runs',E('strong',{},runs.length)),E('div',{class:'metric'},'Completed runs',E('strong',{},runs.filter(r=>r.status==='COMPLETED').length)))),P(E('h2',{},'Development experiment planner'),E('p',{class:'muted'},'Planning and confirmation do not spend API credits. Start approved runs explicitly; the worker executes them in the background. Held-out experiments must use the original verified research checkout.'),planEditor,B('Plan experiment',()=>action(async()=>{const d=await api('/research/experiments','POST',JSON.parse(planEditor.value));await inspect(d.id)}),'primary')),P(E('h2',{},'Existing runs'),table(['Name','Status','Confirmed',''],runs.map(r=>[r.name,badge(r.status),r.confirmed_at?'Yes':'No',B('Inspect',()=>action(()=>inspect(r.id)))]))),details)}
async function scenarioPage(el,token){const rows=await api('/research/scenarios');if(token!==generation)return;const detail=E('div');el.replaceChildren(title('Scenario catalogue','Synthetic research scenarios, not actual student records.'),P(table(['Scenario','Split','Assessment',''],rows.map(r=>[r.scenario_id,r.split,r.assessment_mode,B('View dialogue',()=>action(async()=>{detail.replaceChildren(P(E('h2',{},r.scenario_id),json(await api('/research/scenarios/'+r.id))));detail.scrollIntoView({behavior:'smooth'})}))]))),detail)}
async function annotationPage(el){const [idsL,ids]=input('Scenario IDs, comma-separated','text','D01,D02'),[revL,rev]=input('Reviewer codes','text','R1,R2'),[runL,run]=input('Experiment run ID');const [sourceL,source]=select('Annotation source',[['HUMAN_INDEPENDENT','Independent human labels'],['HUMAN_ADJUDICATED','Adjudicated human labels']]);const csv=E('textarea',{placeholder:'Paste completed annotation CSV here'}),rating=E('textarea',{placeholder:'Paste completed rating CSV here'}),key=E('textarea',{placeholder:'Paste researcher-only rating_key.json here'});const packets=()=>({scenario_ids:ids.value.split(',').map(s=>s.trim()).filter(Boolean),reviewers:rev.value.split(',').map(s=>s.trim()).filter(Boolean)});el.replaceChildren(title('Independent review','Researcher-managed CSV workflow. Keep the condition mapping confidential.'),P(E('h2',{},'Evidence annotation packets'),idsL,revL,B('Download annotation packets',()=>action(async()=>download(await api('/research/annotations/packets','POST',packets(),true),'annotation_packets.zip')),'primary'),sourceL,csv,B('Import submitted human labels',()=>action(async()=>{const x=await api('/research/annotations/import','POST',{csv_text:csv.value,source:source.value});tell('Imported '+x.imported+' message annotations')}))),P(E('h2',{},'Blinded response rating'),E('div',{class:'callout'},'Download is for researchers only. Distribute only the reviewer_packets folder; never share RESEARCHER_ONLY.'),runL,B('Download rating packets',()=>action(async()=>download(await api('/research/ratings/'+run.value+'/packets','POST',packets(),true),'rating_packets_RESEARCHER_ONLY.zip')),'primary'),rating,key,B('Import completed human ratings',()=>action(async()=>{const x=await api('/research/ratings/import','POST',{csv_text:rating.value,key:JSON.parse(key.value)});tell('Imported '+x.imported+' ratings')}))))}
async function adminPage(el,token){
  const [users,invites]=await Promise.all([api('/admin/users'),api('/admin/invites')]);if(token!==generation)return;
  const [emailL,email]=input('Email','email'),[pwL,pw]=input('Temporary password (12+ characters)','password'),[roleL,role]=select('Role',['STUDENT','RESEARCHER','REVIEWER','ADMIN'].map(x=>[x,x]));
  const claimed=invites.filter(x=>x.claimed_by).length,revoked=invites.filter(x=>x.revoked_at).length;
  el.replaceChildren(title('Account management','Manage research access and one-time tester invitations.'),
    P(emailL,pwL,roleL,B('Create account',()=>action(async()=>{await api('/admin/users','POST',{email:email.value,password:pw.value,role:role.value});tell('Account created');render()}),'primary')),
    P(E('h2',{},'Accounts'),table(['Email','Role','Access','Created','Action'],users.map(x=>[x.email,badge(x.role),x.role==='STUDENT'?(x.is_tester?'Tester':'Standard'):'Staff',x.created_at,x.role==='STUDENT'?B(x.is_tester?'Remove tester access':'Grant tester access',()=>action(async()=>{if(!confirm('Change this student account access?'))return;await api('/admin/users/'+x.id+'/tester','PATCH',{is_tester:!x.is_tester});render()})):null]))),
    P(E('h2',{},'Tester invitations'),E('p',{},invites.length?claimed+' redeemed · '+(invites.length-claimed-revoked)+' available · '+revoked+' revoked':'No code batch generated. Use the server-side issuance command in the deployment guide.'),E('p',{class:'muted'},'Plaintext codes are generated once by the operator and never returned by the API.'),
    table(['Invitation ID','Status','Redeemed by','Action'],invites.map(x=>[x.id,x.claimed_by?'Redeemed':x.revoked_at?'Revoked':'Available',users.find(u=>u.id===x.claimed_by)?.email||'—',!x.claimed_by&&!x.revoked_at?B('Revoke',()=>action(async()=>{if(!confirm('Revoke this unused invitation?'))return;await api('/admin/invites/'+x.id+'/revoke','POST');render()})):null]))));
}
async function reviewerPage(el){el.replaceChildren(title('Reviewer workspace','Independent review uses researcher-distributed packets in this release.'),P(E('p',{},'Request your blinded annotation or response-rating packet from the research coordinator. Complete the supplied CSV independently, then return it without consulting model predictions or other reviewers.')))}
(async()=>{try{user=await api('/auth/me');page=user.role==='STUDENT'?'chat':user.role==='REVIEWER'?'reviewer':'research';render()}catch{showAuth()}})();
