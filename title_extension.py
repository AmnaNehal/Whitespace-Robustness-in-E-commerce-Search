"""Exploratory, label-free title-phrase CWRA extension; not part of original pre-specified run."""
import argparse, csv, gzip, json, sqlite3, statistics, re
from collections import defaultdict, Counter
from pathlib import Path
from run_wands import load, IndexedSearch, quality, avg, boot
from research import norm, compact, variants, jac, visible, METHODS, SCENARIOS, write_csv

def build_index(products, queries):
    # Targeted materialization of a phrase index, equivalent to enumerating contiguous title spans
    # of <=8 words then retaining compact keys that are requested. No labels or query_class used.
    keys={compact(s) for q in queries for _,s in variants(q,set())}; limit=max(map(len,keys)); index=defaultdict(Counter)
    for p in products:
        words=norm(p.name).casefold().split(' '); matches=set()
        for i in range(len(words)):
            key=''
            for j in range(i,min(len(words),i+8)):
                key+=words[j]
                if len(key)>limit: break
                if key in keys: matches.add((key,' '.join(words[i:j+1])))
        for key,phrase in matches: index[key][phrase]+=1
    return index

def repair(s,index,arm):
    n=norm(s); opts=index.get(compact(n),{}); key=n.casefold()
    if arm=='normalize': return n,'normalize'
    # Exact observed phrase wins, irrespective of frequency, to avoid rewriting an existing phrase.
    if key in opts: return n,'preserve_exact_title_phrase'
    # Even a rare conflicting phrase blocks the proposed correction; no ground truth used.
    if len(opts)==1:
        phrase,count=next(iter(opts.items()))
        if count>=2: return phrase,'unique_supported_title_phrase'
        return n,'abstain_low_support'
    if len(opts)>1:
        if arm=='title_exact_first_greedy':
            phrase,count=sorted(opts.items(),key=lambda kv:(-kv[1],kv[0]))[0]
            if count>=2: return phrase,'greedy_title_candidate'
        return n,'abstain_ambiguous_title_phrase'
    return n,'no_title_candidate'

def run(root,out):
    ps,qs,labels,_,_=load(root); index=build_index(ps,qs)
    arms=['normalize','title_exact_first_greedy','title_cwra']; plans={}; counts=Counter(); rows=[]
    for q in qs:
      for mr,s in variants(q,set()):
       for a in arms:
        fixed,action=repair(s,index,a); plans[q.id,mr,a]=(fixed,action); counts[a,action]+=1
        rows.append(dict(query_id=q.id,relation=mr,arm=a,input_escaped=visible(s),output_escaped=visible(fixed),action=action,candidate_count=len(index.get(compact(s),{})),candidates=json.dumps(index.get(compact(s),{}),ensure_ascii=True,sort_keys=True)))
    write_csv(out/'title_repair_decisions.csv',rows)
    print('decision counts',counts,flush=True)
    # Reuse actual normalized results from completed main experiment for unchanged inputs.
    cached={};
    with gzip.open(out/'all_executions.csv.gz','rt',encoding='utf-8',newline='') as f:
      for r in csv.DictReader(f):
        if r['arm']=='normalize': cached[r['scenario'],r['method'],r['query_id'],r['relation']]=(set(json.loads(r['returned_ids'])),r['error'])
    db=sqlite3.connect(out/'wands.sqlite'); result=[]; physical=0; logical=0; actions=Counter()
    for sc in SCENARIOS:
      eng=IndexedSearch(db,ps,sc)
      for q in qs:
        vv=variants(q,set()); jud=labels[q.id]; rex={i for i,l in jud.items() if l=='exact'}; rinc={i for i,l in jud.items() if l!='irrelevant'}
        for m in METHODS:
          local={plans[q.id,mr,'normalize'][0]:cached[sc,m,q.id,mr] for mr,s in vv}
          for a in arms:
            per=defaultdict(list); baseline=None; baseerr=''; seen=set()
            for mr,s in vv:
              fixed,act=plans[q.id,mr,a]; logical+=1
              if fixed not in local: local[fixed]=eng.run(m,fixed); physical+=1
              got,err=local[fixed]
              if mr=='BASE': baseline=got; baseerr=err; st='baseline'
              else: st='boundary_change' if mr in ('MR11_JOIN','MR12_SPLIT') else 'separator_change'
              if mr!='BASE' and (s==q.text or (st,s) in seen): continue
              seen.add((st,s)); _,_,f=quality(got,jud,err,relevant=rex); _,_,fi=quality(got,jud,err,True,relevant=rinc)
              j=jac(got,baseline) if not err and not baseerr else 0.; per[st].append((j,f,fi,float(not got),float(bool(err)),len(got&jud.keys())/len(got) if got else None)); actions[sc,m,a,st,act]+=1
            for st,rr in per.items():
              vals=[avg(list(v)) for v in zip(*rr)]; result.append(dict(scenario=sc,method=m,arm=a,query_id=q.id,stratum=st,n=len(rr),jaccard=vals[0],exact_f1=vals[1],inclusive_f1=vals[2],zero_result=vals[3],error=vals[4],coverage=vals[5],score=avg(vals[:2]) if vals[1] is not None else None))
      print('title extension',sc,'complete',flush=True)
    db.close(); write_csv(out/'title_query_metrics.csv',result)
    groups=defaultdict(list); across=defaultdict(list)
    for r in result:
        groups[r['scenario'],r['method'],r['arm'],r['stratum']].append(r); across[r['scenario'],r['arm'],r['stratum'],r['query_id']].append(r)
    mets=['jaccard','exact_f1','inclusive_f1','zero_result','error','coverage','score']; summary=[]
    for (sc,m,a,st),rr in sorted(groups.items()): summary.append(dict(scenario=sc,method=m,arm=a,stratum=st,queries=len(rr),**{k+'_pct':100*avg([r[k] for r in rr]) if avg([r[k] for r in rr]) is not None else None for k in mets}))
    write_csv(out/'title_summary.csv',summary)
    perq=defaultdict(dict)
    for (sc,a,st,q),rr in across.items(): perq[sc,a,st][q]={k:avg([r[k] for r in rr]) for k in mets}
    over=[]; paired=[]
    for (sc,a,st),d in sorted(perq.items()):
      for k in mets:
        vals=[r[k] for r in d.values() if r[k] is not None]; over.append(dict(scenario=sc,arm=a,stratum=st,metric=k,queries=len(vals),mean_pct=100*avg(vals) if vals else None))
        if a=='title_cwra':
          for b in arms[:-1]:
            o=perq[sc,b,st]; ds=[100*(r[k]-o[q][k]) for q,r in d.items() if r[k] is not None and o[q][k] is not None]; v,lo,hi=boot(ds); paired.append(dict(scenario=sc,comparator=b,stratum=st,metric=k,paired_queries=len(ds),delta_pp=v,ci95_low_pp=lo,ci95_high_pp=hi))
    write_csv(out/'title_overall.csv',over); write_csv(out/'title_paired_bootstrap.csv',paired)
    manifest=dict(exploratory=True,logical_cases=logical,new_physical_search_calls=physical,distinct_compact_keys=len(index),ambiguous_compact_keys=sum(len(v)>1 for v in index.values()),decision_counts={a:{act:n for (b,act),n in counts.items() if b==a} for a in arms},note='Title phrase index from original product names only; applies to noisy catalog as clean-reference metadata; no labels used; post-hoc extension, requires external validation.')
    (out/'title_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n'); print(json.dumps(manifest,indent=2),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--dataset',type=Path,required=True); p.add_argument('--output',type=Path,required=True); a=p.parse_args(); run(a.dataset,a.output)
