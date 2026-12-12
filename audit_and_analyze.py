"""Supplemental benchmark audit: observed pair conflicts, query-level inference, and metric sensitivity."""
import argparse, csv, gzip, json, sqlite3, random, statistics, hashlib, math
from pathlib import Path
from collections import defaultdict, Counter
from run_wands import read, avg, boot
from research import write_csv, ARMS, METHODS

def main(root,out):
    pairs=defaultdict(list)
    for r in read(root/'label.csv'): pairs[(r['query_id'],int(r['product_id']))].append(r['label'].lower())
    conflicts=[dict(query_id=q,product_id=p,labels='|'.join(v)) for (q,p),v in pairs.items() if len(set(v))>1]
    write_csv(out/'conflicting_labels.csv',conflicts)
    with sqlite3.connect(out/'wands.sqlite') as db:
        labs=defaultdict(dict)
        for q,p,l in db.execute('select query_id,product_id,label from judgments'): labs[q][p]=l
    exact={q:{p for p,l in d.items() if l=='exact'} for q,d in labs.items()}
    # Aggregation at query level, not treating transformed queries or engines as independent observations.
    groups=defaultdict(lambda:defaultdict(list)); actions=Counter(); counts=Counter(); seen=set(); baseline={}; anchor={}
    with gzip.open(out/'all_executions.csv.gz','rt',encoding='utf-8',newline='') as f:
      for r in csv.DictReader(f):
        sc,m,a,q,st=r['scenario'],r['method'],r['arm'],r['query_id'],r['stratum']; key=(sc,m,a,q); got=set(json.loads(r['returned_ids'])); err=bool(r['error']); counts['rows']+=1
        if st=='baseline':
          baseline[key]=r['input_escaped']
          if a=='raw': anchor[(sc,m,q)]=(got,err)
          continue
        counts['followups']+=1
        if r['input_escaped']==baseline[key]: counts['unchanged_followups']+=1; continue
        # De-duplicate identical transformed inputs within each query/method/arm/scenario.
        sk=(*key,st,r['input_escaped'])
        if sk in seen: counts['duplicate_followups']+=1; continue
        seen.add(sk); counts['distinct_nontrivial_followups']+=1
        actions[(sc,a,st,r['action'])]+=1
        tp=len(got & exact[q]); n=len(got); jn=int(r['judged_retrieved']); er=len(exact[q]); unknown=n-jn
        raw,rawerr=anchor[(sc,m,q)]; aj=len(got&raw)/len(got|raw) if got|raw else 1.0
        d={'jaccard':float(r['jaccard']),'raw_anchor_jaccard':aj if not err and not rawerr else 0.0,'exact_f1':float(r['exact_f1']) if r['exact_f1'] else None,'inclusive_f1':float(r['inclusive_f1']) if r['inclusive_f1'] else None,'coverage':jn/n if n else None,'zero_result':float(not got),'error':float(err), 'exact_precision_lower':tp/n if n else None,'exact_precision_upper':(tp+unknown)/n if n else None,'known_exact_recall':tp/er if er else None,'conservative_f1':2*tp/(n+er) if er else None,'consistency':float(r['consistency'])}
        for k,v in d.items(): groups[(*key,st)][k].append(v)
    pq=[dict(scenario=sc,method=m,arm=a,query_id=q,stratum=st,**{k:avg(v) for k,v in d.items()}) for (sc,m,a,q,st),d in groups.items()]
    write_csv(out/'nontrivial_query_metrics.csv',pq)
    summ=defaultdict(list)
    for r in pq: summ[(r['scenario'],r['method'],r['arm'],r['stratum'])].append(r)
    keys=list(next(iter(groups.values())).keys()); rows=[]; weights=[]
    for (sc,m,a,st),rr in sorted(summ.items()):
        means={k:avg([r[k] for r in rr]) for k in keys}; rows.append(dict(scenario=sc,method=m,arm=a,stratum=st,queries=len(rr),**{k+'_pct':None if v is None else 100*v for k,v in means.items()}))
        for w in (.25,.5,.75):
            vals=[w*r['jaccard']+(1-w)*r['exact_f1'] for r in rr if r['exact_f1'] is not None]; weights.append(dict(scenario=sc,method=m,arm=a,stratum=st,jaccard_weight=w,score_pct=100*avg(vals)))
    write_csv(out/'nontrivial_summary.csv',rows); write_csv(out/'weight_sensitivity.csv',weights)
    write_csv(out/'repair_actions.csv',[dict(scenario=s,arm=a,stratum=t,action=x,n=n) for (s,a,t,x),n in sorted(actions.items())])
    overall=defaultdict(list)
    for r in pq: overall[(r['scenario'],r['arm'],r['stratum'],r['query_id'])].append(r)
    perq={k:{met:avg([r[met] for r in rr]) for met in keys} for k,rr in overall.items()}
    for r in perq.values(): r['score']=avg([r['jaccard'],r['exact_f1']]) if r['exact_f1'] is not None else None
    agg=defaultdict(dict)
    for (sc,a,st,q),r in perq.items(): agg[sc,a,st][q]=r
    over=[]; paired=[]
    for (sc,a,st),d in sorted(agg.items()):
      for met in [*keys,'score']:
        vals=[r[met] for r in d.values() if r[met] is not None]; over.append(dict(scenario=sc,arm=a,stratum=st,metric=met,queries=len(vals),mean_pct=100*avg(vals) if vals else None))
        if a=='cwra':
          for b in ARMS[:-1]:
            other=agg[sc,b,st]; ds=[100*(r[met]-other[q][met]) for q,r in d.items() if r[met] is not None and other[q][met] is not None]; delta,lo,hi=boot(ds); paired.append(dict(scenario=sc,comparator=b,stratum=st,metric=met,paired_queries=len(ds),delta_pp=delta,ci95_low_pp=lo,ci95_high_pp=hi))
    write_csv(out/'overall_query_macro.csv',over); write_csv(out/'overall_paired_bootstrap.csv',paired)
    audit=dict(total_annotations=sum(map(len,pairs.values())),unique_pairs=len(pairs),duplicate_pairs=sum(len(v)>1 for v in pairs.values()),extra_duplicate_rows=sum(len(v)-1 for v in pairs.values()),conflicting_pairs=len(conflicts),usable_unique_pairs=sum(map(len,labs.values())),queries_with_exact=sum(bool(v) for v in exact.values()),**counts)
    (out/'audit.json').write_text(json.dumps(audit,indent=2)+'\n'); print(json.dumps(audit,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--dataset',type=Path,required=True); p.add_argument('--output',type=Path,required=True); a=p.parse_args(); main(a.dataset,a.output)
