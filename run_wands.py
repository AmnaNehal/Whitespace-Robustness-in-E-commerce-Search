"""Real WANDS benchmark adapter. No synthetic relevance labels; Python standard library."""
import argparse,csv,gzip,hashlib,json,random,sqlite3,statistics,platform
from collections import defaultdict,Counter
from functools import lru_cache
from pathlib import Path
from research import Product,Query,Repair,Search,variants,norm,compact,noisy_name,jac,visible,METHODS,ARMS,SCENARIOS,write_csv

EXPECTED={'product.csv':42994,'query.csv':480,'label.csv':233448}

def read(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f,delimiter='\t'))

def load(root,fixture=False):
    paths={name:root/name for name in EXPECTED}
    rows={name:read(path) for name,path in paths.items()}
    counts={k:len(v) for k,v in rows.items()}
    if not fixture and counts!=EXPECTED: raise ValueError(f'Unexpected WANDS row counts: {counts}; expected {EXPECTED}. Do not silently use partial data.')
    products=[Product(int(r['product_id']),r['product_name'],r['product_class'] or '', '', 'wands') for r in rows['product.csv']]
    queries=[Query(r['query_id'],r['query'],'keyword','') for r in rows['query.csv']]
    ids={p.id for p in products}; qids={q.id for q in queries}
    if len(ids)!=len(products) or len(qids)!=len(queries): raise ValueError('Duplicate product/query ID')
    labels=defaultdict(dict); conflicts=defaultdict(set)
    for r in rows['label.csv']:
        q,p,l=r['query_id'],int(r['product_id']),r['label'].strip().lower()
        if q not in qids or p not in ids or l not in {'exact','partial','irrelevant'}: raise ValueError(f'Invalid label {r}')
        if p in labels[q] and labels[q][p]!=l: conflicts[q].add(p)
        labels[q][p]=l
    for q,ps in conflicts.items():
        for p in ps: del labels[q][p]
    print('Excluded conflicting query-product pairs:',sum(map(len,conflicts.values())),flush=True)
    if set(labels)!=qids: raise ValueError('Queries without any judgments')
    hashes={}
    for k,v in paths.items():
        with v.open('rb') as f: hashes[k]=hashlib.file_digest(f,'sha256').hexdigest()
    return products,queries,labels,counts,hashes

class IndexedSearch(Search):
    """Same retrieval semantics as original; cached postings for Python methods."""
    def __init__(self,db,products,scenario):
        super().__init__(db,products,scenario)
        self.all_ids={i for i,n in self.names}; self.postings=defaultdict(set)
        for i,terms in self.tokens:
            for term in terms: self.postings[term].add(i)
        self.substring=lru_cache(maxsize=256)(self._substring)
    def _substring(self,t):
        return self.all_ids if not t else {i for i,n in self.names if t in n}
    def run(self,method,q):
        if method not in ('S5','S6'): return super().run(method,q)
        terms=q.lower().split(' ')
        sets=[self.substring(t) if method=='S5' else self.postings.get(t,set()) for t in terms]
        return set.intersection(*sets),''

def quality(got,labels,err,inclusive=False,relevant=None):
    # Unknown items stay unknown, never silently relabeled irrelevant.
    if relevant is None: relevant={i for i,l in labels.items() if l=='exact' or (inclusive and l=='partial')}
    judged=got & labels.keys(); tp=len(got & relevant)
    # Conditional precision is undefined if only unjudged items were returned.
    p=(tp/len(judged) if judged else (0.0 if not got and relevant else None))
    r=tp/len(relevant) if relevant else None
    f=(2*tp/(len(judged)+len(relevant)) if relevant else None)
    if err and relevant: p=r=f=0.0
    return p,r,f

def avg(vals):
    vals=[v for v in vals if v is not None]; return statistics.fmean(vals) if vals else None

def pct(x): return None if x is None else 100*x

def boot(ds,seed=20261212):
    if not ds: return None,None,None
    rng=random.Random(seed); n=len(ds)
    vals=sorted(sum(rng.choices(ds,k=n))/n for _ in range(2000))
    return avg(ds),vals[49],vals[1949]

def run(root,out,fixture=False):
    products,queries,labels,counts,hashes=load(root,fixture)
    out.mkdir(parents=True,exist_ok=True)
    dbpath=out/'wands.sqlite'; dbpath.unlink(missing_ok=True); db=sqlite3.connect(dbpath)
    db.executescript('CREATE TABLE products(id INTEGER PRIMARY KEY,name TEXT,category TEXT,noisy_name TEXT); CREATE TABLE queries(id TEXT PRIMARY KEY,text TEXT); CREATE TABLE judgments(query_id TEXT,product_id INTEGER,label TEXT,PRIMARY KEY(query_id,product_id));')
    db.executemany('INSERT INTO products VALUES(?,?,?,?)',[(p.id,p.name,p.category,noisy_name(p)) for p in products]); db.executemany('INSERT INTO queries VALUES(?,?)',[(q.id,q.text) for q in queries]); db.executemany('INSERT INTO judgments VALUES(?,?,?)',[(q,i,l) for q,d in labels.items() for i,l in d.items()]);
    for scenario,col in [('clean','name'),('noisy_catalog','noisy_name')]:
        db.execute(f'CREATE VIRTUAL TABLE fts_{scenario} USING fts5(name, tokenize="unicode61")'); db.execute(f'INSERT INTO fts_{scenario}(rowid,name) SELECT id,{col} FROM products')
    db.commit()
    repair=Repair(products) # product_class only; no relevance judgments or query dictionary supplied
    perq=[]; perrel=defaultdict(lambda: defaultdict(list)); executions=physical=0; writer=None
    with gzip.open(out/'all_executions.csv.gz','wt',encoding='utf-8',newline='',compresslevel=3) as fh:
      for scenario in SCENARIOS:
        engine=IndexedSearch(db,products,scenario)
        for qi,q in enumerate(queries):
          # MR11/12 model simulated boundary errors, not confirmed real typos; separate stratum.
          vv=variants(q,set()); jud=labels[q.id]; rex={i for i,l in jud.items() if l=='exact'}; rinc={i for i,l in jud.items() if l in ('exact','partial')}
          for method in METHODS:
            cache={}
            for arm in ARMS:
              baseline=None; baseerr=''; groups=defaultdict(list)
              for mr,s in vv:
                fixed,action,opts=repair.apply(s,arm)
                if fixed not in cache: cache[fixed]=engine.run(method,fixed); physical+=1
                got,err=cache[fixed]; executions+=1
                if mr=='BASE': baseline=got; baseerr=err
                overlap=jac(got,baseline) if not err and not baseerr else 0.0
                exact=quality(got,jud,err,relevant=rex); incl=quality(got,jud,err,True,relevant=rinc)
                judged_n=len(got & jud.keys()); stratum='baseline' if mr=='BASE' else ('boundary_change' if mr in ('MR11_JOIN','MR12_SPLIT') else 'separator_change')
                row=dict(scenario=scenario,method=method,arm=arm,query_id=q.id,relation=mr,stratum=stratum,input_escaped=visible(s),output_escaped=visible(fixed),action=action,candidate_count=len(opts),retrieved_count=len(got),judged_retrieved=judged_n,unjudged_retrieved=len(got)-judged_n,judged_coverage=judged_n/len(got) if got else None,consistency=int(not err and not baseerr and got==baseline),jaccard=overlap,exact_precision=exact[0],exact_recall=exact[1],exact_f1=exact[2],inclusive_precision=incl[0],inclusive_recall=incl[1],inclusive_f1=incl[2],error=err)
                if writer is None: writer=csv.DictWriter(fh,fieldnames=[*row,'returned_ids']); writer.writeheader()
                writer.writerow({**row,'returned_ids':json.dumps(sorted(got),separators=(',',':'))})
                groups[stratum].append(row)
                for k in ('jaccard','consistency','exact_f1','inclusive_f1','judged_coverage'):
                    perrel[(scenario,method,arm,mr)][k].append(row[k])
              for stratum,rr in groups.items():
                a={k:avg([x[k] for x in rr]) for k in ('consistency','jaccard','exact_precision','exact_recall','exact_f1','inclusive_precision','inclusive_recall','inclusive_f1','judged_coverage')}
                # Real-benchmark 2-component score is NOT equivalent to synthetic 4-component score.
                score=avg([a['jaccard'],a['exact_f1']]) if a['exact_f1'] is not None else None
                perq.append(dict(scenario=scenario,method=method,arm=arm,query_id=q.id,stratum=stratum,n=len(rr),**a,robustness_2component=score,errors=sum(bool(x['error']) for x in rr),empty_results=sum(x['retrieved_count']==0 for x in rr)))
          if (qi+1)%40==0: print(scenario,qi+1,'/',len(queries),flush=True)
    integrity=db.execute('PRAGMA integrity_check').fetchone()[0]; db.close(); assert integrity=='ok'
    write_csv(out/'query_metrics.csv',perq)
    groups=defaultdict(list)
    for r in perq: groups[(r['scenario'],r['method'],r['arm'],r['stratum'])].append(r)
    summary=[]; paired=[]
    metric_keys=('consistency','jaccard','exact_precision','exact_recall','exact_f1','inclusive_precision','inclusive_recall','inclusive_f1','judged_coverage','robustness_2component')
    for (sc,m,a,st),rr in sorted(groups.items()):
        summary.append(dict(scenario=sc,method=m,arm=a,stratum=st,queries=len(rr),cases=sum(r['n'] for r in rr),queries_with_exact_labels=sum(r['exact_f1'] is not None for r in rr),**{k+'_pct':pct(avg([r[k] for r in rr])) for k in metric_keys},errors=sum(r['errors'] for r in rr),empty_results=sum(r['empty_results'] for r in rr)))
        if a=='cwra' and st!='baseline':
            for comp in ARMS[:-1]:
                other={r['query_id']:r for r in groups[(sc,m,comp,st)]}
                for k in ('jaccard','exact_f1','robustness_2component'):
                    ds=[100*(r[k]-other[r['query_id']][k]) for r in rr if r[k] is not None and other[r['query_id']][k] is not None]
                    d,lo,hi=boot(ds); paired.append(dict(scenario=sc,method=m,stratum=st,comparator=comp,metric=k,paired_queries=len(ds),mean_delta_pp=d,bootstrap_95_low_pp=lo,bootstrap_95_high_pp=hi))
    write_csv(out/'summary.csv',summary); write_csv(out/'paired_bootstrap.csv',paired)
    write_csv(out/'by_transformation.csv',[dict(scenario=k[0],method=k[1],arm=k[2],relation=k[3],n=len(v['jaccard']),**{m+'_pct':pct(avg(x)) for m,x in v.items()}) for k,v in sorted(perrel.items())])
    manifest=dict(data_origin='TEST FIXTURE, NOT REAL WANDS' if fixture else 'Wayfair WANDS local files, source authenticity depends on supplied files',source='https://github.com/wayfair/WANDS',row_counts=counts,sha256=hashes,products=len(products),queries=len(queries),unique_judgments=sum(map(len,labels.values())),conflict_policy='Identical duplicate labels collapsed; conflicting pairs excluded and treated as unjudged',label_counts=dict(Counter(l for d in labels.values() for l in d.values())),catalog_noise_products=sum(noisy_name(p)!=p.name for p in products),logical_search_executions=executions,physical_search_calls=physical,cache_note='identical method/input within query/scenario reused',sqlite=sqlite3.sqlite_version,python=platform.python_version(),integrity=integrity,identity_and_negative_tests='not scored: WANDS lacks verified SKU identity pairs and negative-query oracle',score='equal mean of Jaccard and judged-pool F1; different from synthetic score',bootstrap='paired query-level percentile bootstrap, 2000 resamples, descriptive unadjusted intervals')
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n'); print(json.dumps(manifest,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--dataset',required=True,type=Path); p.add_argument('--output',required=True,type=Path); p.add_argument('--fixture',action='store_true',help='Allow a small synthetic test fixture; never report as real data'); a=p.parse_args(); run(a.dataset,a.output,a.fixture)
