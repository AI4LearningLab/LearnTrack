"""Structural validation of the v1 pack. Checks structure only, not educational correctness."""
import json, sys, re, csv, collections, os
P=sys.argv[1]; J=lambda f: json.load(open(os.path.join(P,f),encoding='utf-8'))
dom,top,kc,mc,rel=J('domains.json'),J('topics.json'),J('knowledge_components.json'),J('misconceptions.json'),J('relationships.json')
ok=lambda c,m: print(('PASS ' if c else 'FAIL ')+m)
kcid=[k['id'] for k in kc]; K=set(kcid); T={t['id'] for t in top}
ok(len(dom)==1,f'domains={len(dom)}'); ok(len(top)==9,f'topics={len(top)}'); ok(len(kc)==20,f'KCs={len(kc)}'); ok(len(mc)==20,f'misconceptions={len(mc)}'); ok(len(rel)==18,f'edges={len(rel)}')
ok(len(K)==len(kcid),'KC ids unique'); ok(all(k['topic_id'] in T for k in kc),'KC topic refs valid')
ok(all(m['concept_id'] in K for m in mc),'misconception concept refs valid'); ok(len({m['id'] for m in mc})==20,'misconception ids unique')
ok(all(e['source'] in K and e['target'] in K for e in rel),'edge endpoints valid')
pairs=collections.Counter((e['source'],e['target']) for e in rel); ok(max(pairs.values())==1,'no duplicate (source,target) edges')
g=collections.defaultdict(list); [g[e['source']].append(e['target']) for e in rel]
st={}
def dfs(u):
    st[u]=1
    for v in g[u]:
        if st.get(v)==1 or (v not in st and dfs(v)): return True
    st[u]=2; return False
ok(not any(dfs(u) for u in K if u not in st),'mandatory graph acyclic')
deg=collections.Counter([e['source'] for e in rel]+[e['target'] for e in rel]); print('INFO isolated KCs (no edges):',sorted(K-set(deg)))
print('INFO review_status values:',collections.Counter(x['review_status'] for x in kc+mc+rel))
# cypher consistency
cy=open(os.path.join(P,'concept_graph.cypher'),encoding='utf-8').read()
cyk=set(re.findall(r'MERGE \(k:Concept \{id:"(\w+)"\}\)',cy)); cym=set(re.findall(r'MERGE \(m:Misconception \{id:"(\w+)"\}\)',cy))
cye={(a,b,s) for a,b,s in re.findall(r'MATCH \(a:Concept \{id:"(\w+)"\}\), \(b:Concept \{id:"(\w+)"\}\) MERGE \(a\)-\[r:PREREQUISITE_OF \{scope:"(\w+)"\}\]',cy)}
ok(cyk==K,f'cypher concepts == JSON ({len(cyk)})'); ok(cym=={m["id"] for m in mc},f'cypher misconceptions == JSON ({len(cym)})')
ok(cye=={(e['source'],e['target'],e['scope']) for e in rel},f'cypher edges == JSON ({len(cye)})')
print('INFO cypher Concept ids namespaced?', any(':' in k for k in cyk), '| Topic ids namespaced?', 'DSA:FOUNDATIONS' in cy)
# scenarios
S=[]; 
for f,n in [('development_scenarios.json',8),('evaluation_scenarios.json',30),('challenge_scenarios.json',6)]:
    s=J(f); ok(len(s)==n,f'{f} count={len(s)}'); S+=s
ok(len({s['id'] for s in S})==44,'44 unique scenario ids'); ok(all(s['target_concept'] in K for s in S),'all target_concept valid KCs')
mids=[t['id'] for s in S for t in s['history']+[s['final']]]; ok(len(mids)==len(set(mids)),'message ids unique')
ok(all(all(t['role']==('assistant' if i%2==0 else 'student') for i,t in enumerate(s['history'])) for s in S),'histories alternate assistant/student')
ok(all('synthetic' in s['provenance'] and s['review_status']=='PENDING' for s in S),'all marked synthetic + PENDING')
st_turns=sum(1 for s in S if s['split']=='evaluation' for t in s['history'] if t['role']=='student'); ok(st_turns==90,f'main historical student turns={st_turns} (D18 expects 90)')
print('INFO student turns per history:',collections.Counter(sum(t['role']=='student' for t in s['history']) for s in S))
print('INFO opportunity_id == message id for every student turn:',all(t.get('opportunity_id')==t['id'] for s in S for t in s['history'] if t['role']=='student'))
print('INFO each student turn in its own session:',all(len({t['session'] for t in s['history']})==sum(t['role']=='student' for t in s['history']) for s in S))
print('INFO main targets per KC:',dict(sorted(collections.Counter(s['target_concept'] for s in S if s['split']=='evaluation').items())))
print('INFO KCs never a main target:',sorted(K-{s['target_concept'] for s in S if s['split']=='evaluation'}))
print('INFO KCs never a target in any split:',sorted(K-{s['target_concept'] for s in S}))
print('INFO main categories:',collections.Counter(s['category'] for s in S if s['split']=='evaluation'))
# review copy
R={r['id']:r for r in J('review_scenarios.json')}
ok(set(R)=={s['id'] for s in S},'review ids == scenario ids'); ok(all(R[s['id']]['history']==s['history'] and R[s['id']]['final']==s['final'] for s in S),'review dialogue identical to source')
ok(all(not ({'category','target_concept'} & set(r)) for r in R.values()),'review copy strips category/target_concept')
# annotation template
rows=list(csv.DictReader(open(os.path.join(P,'annotation_template.csv'),encoding='utf-8',newline='')))
need={t['id'] for s in S for t in s['history'] if t['role']=='student'}|{s['final']['id'] for s in S}
have={r['message_id'] for r in rows}; print(f'INFO annotation_template rows={len(rows)} scenarios={len({r["scenario_id"] for r in rows})}; missing student/final ids={len(need-have)}; extra={len(have-need)}')
if need-have: print('     missing sample:',sorted(need-have)[:12])
rr=open(os.path.join(P,'response_ratings_template.csv'),encoding='utf-8').readline().strip().split(','); rub=J('response_rubric.json')
print('INFO ratings template flag columns:',[c for c in rr if c not in ('rater_id','scenario_id','blind_response_id','notes','correctness','relevance','pedagogical_fit','personalization','continuity')])
print('INFO rubric flags:',rub['flags'])
