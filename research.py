"""Reproducible synthetic whitespace robustness study. Python stdlib only."""
from __future__ import annotations
import argparse, csv, hashlib, json, platform, random, re, sqlite3, statistics, sys, unicodedata
from collections import defaultdict, Counter
from dataclasses import dataclass, asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATEGORIES = ['wireless mouse','gaming keyboard','usb cable','phone case','laptop stand','desk lamp','water bottle','coffee mug','running shoes','yoga mat','travel bag','wall clock','office chair','table fan','hand blender','rice cooker','electric kettle','hair dryer','face towel','bath mat','garden hose','plant pot','solar light','bike helmet','tool box','measuring tape','paper notebook','gel pen','photo frame','picture book','storage box','bread maker','air purifier','floor mop','door lock','power bank','camera lens','baby blanket','dinner plate','camping tent']
BRANDS = ['Veltra','Nexaro','Orvix','Lumera','Zentho','Kivora','Solvex','Aveniq','Novaro','Tavelo']
MODELS = ['Max','Plus','Mini','Lite','Pro','Air','Neo','Prime']
METHODS = {'S1':'SQLite LIKE raw','S2':'SQLite LIKE normalized','S3':'SQLite FTS5 phrase','S4':'SQLite FTS5 bare terms','S5':'Python term substring','S6':'Python exact tokens'}
ARMS = ['raw','normalize','greedy_catalog','exact_first_greedy','cwra']
SCENARIOS = ['clean','noisy_catalog']

def norm(s): return ' '.join(s.split())
def compact(s): return ''.join(s.split()).casefold()
def visible(s): return s.encode('unicode_escape').decode('ascii')
def js(x): return json.dumps(x,ensure_ascii=True,sort_keys=True,separators=(',',':'))
def mean(x): return statistics.fmean(x) if x else None

def write_csv(path, rows):
    rows=list(rows)
    if not rows: return
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)

@dataclass(frozen=True)
class Product:
    id:int; name:str; category:str; sku:str; cohort:str
@dataclass(frozen=True)
class Query:
    id:str; text:str; kind:str; target:str

def generate(seed):
    rng=random.Random(seed); products=[]
    def add(name,category,sku='',cohort='core'):
        products.append(Product(len(products)+1,name,category,sku,cohort))
    for cat in CATEGORIES:
        add(f'{cat.title()} {rng.choice(MODELS)}',cat)
        add(f'{rng.choice(BRANDS)} {cat.title()}',cat)
    for cat in rng.choices(CATEGORIES,k=20):
        add(f'{rng.choice(BRANDS)} {cat.title()} {rng.choice(MODELS)}',cat)
    # Challenges deliberately include reordered/nonconsecutive words and lexical distractors.
    for cat in CATEGORIES:
        a,b=cat.split(); add(f'{b.title()} With {a.title()} Feature',cat,cohort='reordered')
        add(f'{a.title()} {b.title()}ish Accessory','accessory for '+cat,cohort='substring_distractor')
    pairs=[]
    for i in range(30):
        prefix=f'ZX{chr(65+i//26)}{chr(65+i%26)}'; num=str(100+i)
        a=f'{prefix} {num}'; b=f'{prefix}{num}'
        add(f'{a} Precision Module','precision module',a,'collision_pair')
        add(f'{b} Precision Module','precision module',b,'collision_pair'); pairs.append((a,b))
    for i in range(20):
        sku=f'QK{chr(65+i)} {500+i}'; add(f'{sku} Control Unit','control unit',sku,'unique_sku')
    queries=[Query(f'K{i+1:03}',c,'keyword',c) for i,c in enumerate(CATEGORIES)]
    queries += [Query(f'N{i+1:03}',f'phantom{chr(97+i)} artifact','negative','') for i in range(10)]
    queries += [Query(f'I{i+1:03}',p.sku,'identifier',p.sku) for i,p in enumerate(p for p in products if p.sku)]
    return products,queries,pairs

def oracle(q,products):
    # Labels derived from generation metadata, never from the output of a search engine.
    if q.kind=='negative': return set()
    if q.kind=='keyword': return {p.id for p in products if p.category==q.target}
    return {p.id for p in products if p.sku==q.target}

def variants(q,colliding):
    s=q.text; chunks=s.split(); out=[('BASE',s),('MR01_LEADING',' '+s),('MR02_TRAILING',s+' ')]
    if len(chunks)>1:
        for code,sep in [('MR03_DOUBLE','  '),('MR04_TAB','\t'),('MR05_NBSP','\u00a0'),('MR06_NEWLINE','\n'),('MR07_NARROW_NBSP','\u202f'),('MR08_EM_SPACE','\u2003'),('MR09_MIXED',' \t\u00a0')]:
            out.append((code,sep.join(chunks)))
    out.append(('MR10_COMBINED','\t '+'  '.join(chunks)+'\u00a0 '))
    # Boundary-changing perturbations are invariant ONLY for unambiguous keyword/identifier intents.
    if q.kind in ('keyword','negative') or (q.kind=='identifier' and compact(s) not in colliding):
        if len(chunks)>1: out.append(('MR11_JOIN',''.join(chunks)))
        if len(chunks[0])>=4: out.append(('MR12_SPLIT',chunks[0][:2]+' '+chunks[0][2:]+(' '+' '.join(chunks[1:]) if len(chunks)>1 else '')))
    return out

class Repair:
    def __init__(self,products):
        # Catalog metadata is available at deployment; no oracle/query labels used.
        categories={norm(p.category).casefold():norm(p.category) for p in products}
        skus={norm(p.sku).casefold():norm(p.sku) for p in products if p.sku}
        self.categories=categories; self.skus=skus
        self.index=defaultdict(set)
        for word in set(categories.values())|set(skus.values()): self.index[compact(word)].add(word)
    def apply(self,q,arm):
        n=norm(q); key=n.casefold(); options=sorted(self.index.get(compact(n),()),key=lambda v:(v.casefold(),v))
        if arm=='raw': return q,'raw',options
        if arm=='normalize': return n,'collapse_whitespace',options
        if arm=='greedy_catalog': return (options[0] if options else n),'greedy_first_candidate' if options else 'no_candidate',options
        # Exact known catalog forms take precedence, especially distinct SKU identities.
        if key in self.skus: return self.skus[key],'preserve_known_identifier',options
        if key in self.categories: return self.categories[key],'preserve_known_category',options
        if len(options)==1: return options[0],'unique_catalog_repair',options
        if len(options)>1:
            if arm=='exact_first_greedy': return options[0],'greedy_ambiguous_candidate',options
            return n,'abstain_ambiguous_collision',options
        return n,'normalize_unknown_no_guess',options

def noisy_name(p):
    # Keep SKUs intact; inject catalog-side formatting noise into category words in non-SKU titles.
    if p.sku: return p.name
    sep=['  ','\t','\u00a0','\u202f','\u2003'][p.id%5]
    return sep.join(p.name.split()) if p.id%3!=0 else p.name

def create_db(path,products,queries,pairs):
    if path.exists(): path.unlink()
    db=sqlite3.connect(path)
    db.executescript('CREATE TABLE products(id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, sku TEXT NOT NULL, cohort TEXT NOT NULL, noisy_name TEXT NOT NULL); CREATE TABLE queries(id TEXT PRIMARY KEY, text TEXT, kind TEXT, target TEXT); CREATE TABLE oracle(query_id TEXT, product_id INTEGER, PRIMARY KEY(query_id,product_id)); CREATE TABLE identity_pairs(pair_id TEXT PRIMARY KEY, spaced TEXT, compact TEXT); CREATE TABLE test_cases(case_id TEXT PRIMARY KEY, query_id TEXT, relation TEXT, query_text TEXT);')
    db.executemany('INSERT INTO products VALUES(?,?,?,?,?,?)',[(p.id,p.name,p.category,p.sku,p.cohort,noisy_name(p)) for p in products]); db.executemany('INSERT INTO queries VALUES(?,?,?,?)',[(q.id,q.text,q.kind,q.target) for q in queries]); db.executemany('INSERT INTO oracle VALUES(?,?)',[(q.id,i) for q in queries for i in sorted(oracle(q,products))]); db.executemany('INSERT INTO identity_pairs VALUES(?,?,?)',[(f'P{i+1:03}',a,b) for i,(a,b) in enumerate(pairs)])
    for scenario,col in [('clean','name'),('noisy_catalog','noisy_name')]:
        db.execute(f'CREATE VIRTUAL TABLE fts_{scenario} USING fts5(name, tokenize="unicode61")')
        db.execute(f'INSERT INTO fts_{scenario}(rowid,name) SELECT id,{col} FROM products')
    colliding={compact(a) for a,b in pairs}
    db.executemany('INSERT INTO test_cases VALUES(?,?,?,?)',[(q.id+'_'+mr,q.id,mr,s) for q in queries for mr,s in variants(q,colliding)])
    db.commit(); return db

class Search:
    def __init__(self,db,products,scenario):
        self.db=db; self.scenario=scenario; self.col='name' if scenario=='clean' else 'noisy_name'
        self.names=[(p.id,(p.name if scenario=='clean' else noisy_name(p)).lower()) for p in products]
        self.tokens=[(i,set(n.split(' '))) for i,n in self.names]
    def run(self,method,q):
        try:
            if method in ('S1','S2'):
                if method=='S2': q=norm(q)
                q=q.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
                return {r[0] for r in self.db.execute(f"SELECT id FROM products WHERE {self.col} LIKE ? ESCAPE '\\'",('%'+q+'%',))},''
            if method in ('S3','S4'):
                expr='"'+q.replace('"','""')+'"' if method=='S3' else q
                return {r[0] for r in self.db.execute(f'SELECT rowid FROM fts_{self.scenario} WHERE fts_{self.scenario} MATCH ?',(expr,))},''
            terms=q.lower().split(' ')
            if method=='S5': return {i for i,n in self.names if all(t in n for t in terms)},''
            return {i for i,t in self.tokens if all(w in t for w in terms)},''
        except sqlite3.OperationalError as e: return set(),str(e)

def measures(result,expected,error=''):
    if error: return 0,0,0,0
    tp=len(result&expected); precision=tp/len(result) if result else float(not expected); recall=tp/len(expected) if expected else 1.0
    f1=2*precision*recall/(precision+recall) if precision+recall else 0.0
    return precision,recall,f1,int(result==expected)
def jac(a,b): return len(a&b)/len(a|b) if a|b else 1.0

def classify(base,got,expected,err):
    if err: return 'parsing_error'
    if got==expected: return 'correct'
    if not expected: return 'false_addition'
    if not got: return 'total_loss'
    if expected-got and got-expected: return 'mixed_loss_addition'
    if expected-got: return 'partial_loss'
    return 'false_addition'

def run_study(seed,root):
    data=root/'data'; res=root/'results'; data.mkdir(parents=True,exist_ok=True); res.mkdir(parents=True,exist_ok=True)
    products,queries,pairs=generate(seed); db=create_db(data/'catalog.sqlite',products,queries,pairs); repair=Repair(products); colliding={compact(a) for a,b in pairs}
    write_csv(data/'products.csv',[dict(asdict(p),noisy_name=noisy_name(p),name_escaped=visible(p.name),noisy_name_escaped=visible(noisy_name(p))) for p in products]); write_csv(data/'queries.csv',[dict(asdict(q),expected_ids=js(sorted(oracle(q,products)))) for q in queries]); write_csv(data/'test_cases.csv',[dict(case_id=q.id+'_'+mr,query_id=q.id,kind=q.kind,relation=mr,query_text=s,escaped=visible(s)) for q in queries for mr,s in variants(q,colliding)])
    write_csv(data/'identity_pairs.csv',[dict(pair_id=f'P{i+1:03}',spaced=a,compact=b) for i,(a,b) in enumerate(pairs)])
    rows=[]; sens=[]; amb=[]; lookup={}; executions=0
    for scenario in SCENARIOS:
        engine=Search(db,products,scenario)
        for method in METHODS:
            for arm in ARMS:
                for q in queries:
                    expected=oracle(q,products); baseline=None; base_err=''; base_correct=0
                    for mr,s in variants(q,colliding):
                        repaired,decision,opts=repair.apply(s,arm); got,err=engine.run(method,repaired); executions+=1
                        p,r,f,correct=measures(got,expected,err)
                        if mr=='BASE': baseline=got; base_err=err; base_correct=correct
                        invariant=int(not err and not base_err and got==baseline); overlap=jac(got,baseline) if not err and not base_err else 0
                        row=dict(scenario=scenario,method=method,arm=arm,query_id=q.id,kind=q.kind,relation=mr,input_escaped=visible(s),output_escaped=visible(repaired),repair_action=decision,candidate_count=len(opts),candidates=js(opts),expected_ids=js(sorted(expected)),returned_ids=js(sorted(got)),baseline_ids=js(sorted(baseline)),expected_count=len(expected),returned_count=len(got),false_negatives=len(expected-got),false_positives=len(got-expected),error=err,consistency=invariant,jaccard=overlap,precision=p,recall=r,f1=f,exact_correct=correct,joint_pass=int(invariant and base_correct and correct),failure_type=classify(baseline,got,expected,err))
                        rows.append(row)
                        if mr=='BASE': lookup[(scenario,method,arm,q.text)]=(got,err,expected)
                    # end query
                for i,(a,b) in enumerate(pairs):
                    # Reuse the actually executed baseline results; no extra search calls.
                    x,xe,ex=lookup[(scenario,method,arm,a)]; y,ye,ey=lookup[(scenario,method,arm,b)]
                    sens.append(dict(scenario=scenario,method=method,arm=arm,pair_id=f'P{i+1:03}',spaced=a,compact=b,spaced_expected=js(sorted(ex)),compact_expected=js(sorted(ey)),spaced_returned=js(sorted(x)),compact_returned=js(sorted(y)),different=int(not xe and not ye and x!=y),identity_pass=int(not xe and not ye and x==ex and y==ey and not x&y),collision=int(not xe and not ye and bool(x&y)),spaced_error=xe,compact_error=ye))
                for i,(a,b) in enumerate(pairs):
                    # No unique intended SKU exists for this deliberately ambiguous query.
                    prefix,num=a.split(); s=prefix+' '+num[0]+' '+num[1:]; repaired,decision,opts=repair.apply(s,arm); got,err=engine.run(method,repaired); executions+=1
                    amb.append(dict(scenario=scenario,method=method,arm=arm,pair_id=f'P{i+1:03}',query=visible(s),corrected=visible(repaired),action=decision,candidates=js(opts),abstained=int(decision=='abstain_ambiguous_collision'),forced_candidate=int(repaired.casefold() in {a.casefold(),b.casefold()}),returned_any=int(bool(got)),returned_ids=js(sorted(got)),error=err))
    db.close()
    write_csv(res/'all_executions.csv',rows); write_csv(res/'identity_sensitivity.csv',sens); write_csv(res/'ambiguous_queries.csv',amb)
    summary=[]; byrel=[]; bykind=[]; failures=[]; weights=[]; repair_actions=[]
    for scenario in SCENARIOS:
      for method in METHODS:
       for arm in ARMS:
        group=[r for r in rows if (r['scenario'],r['method'],r['arm'])==(scenario,method,arm)]; follow=[r for r in group if r['relation']!='BASE']; pos=[r for r in follow if r['kind']!='negative']; neg=[r for r in follow if r['kind']=='negative']; sg=[r for r in sens if (r['scenario'],r['method'],r['arm'])==(scenario,method,arm)]; ag=[r for r in amb if (r['scenario'],r['method'],r['arm'])==(scenario,method,arm)]
        # Macro-average by original query to avoid overweighting queries with more applicable transformations.
        def macro(rr,key):
            per=defaultdict(list)
            for r in rr: per[r['query_id']].append(r[key])
            return mean([mean(v) for v in per.values()])
        comps=[macro(pos,'jaccard'),macro(pos,'f1'),macro(neg,'exact_correct'),mean([r['identity_pass'] for r in sg])]; score=100*mean(comps)
        level='Very High' if score>=95 else 'High' if score>=80 else 'Moderate' if score>=60 else 'Low' if score>=40 else 'Very Low'
        summary.append(dict(scenario=scenario,method=method,method_name=METHODS[method],arm=arm,baseline_count=len(group)-len(follow),followup_count=len(follow),positive_followups=len(pos),negative_followups=len(neg),overall_consistency_pct=100*mean([r['consistency'] for r in follow]),positive_consistency_pct=100*macro(pos,'consistency'),negative_rejection_pct=100*comps[2],positive_jaccard_pct=100*comps[0],positive_f1_pct=100*comps[1],positive_precision_pct=100*macro(pos,'precision'),positive_recall_pct=100*macro(pos,'recall'),positive_exact_pct=100*macro(pos,'exact_correct'),positive_joint_pass_pct=100*macro(pos,'joint_pass'),baseline_exact_pct=100*mean([r['exact_correct'] for r in group if r['relation']=='BASE']),identity_pass_pct=100*comps[3],identity_collision_pct=100*mean([r['collision'] for r in sg]),ambiguous_abstention_pct=100*mean([r['abstained'] for r in ag]),ambiguous_forced_candidate_pct=100*mean([r['forced_candidate'] for r in ag]),ambiguous_returned_any_pct=100*mean([r['returned_any'] for r in ag]),parsing_errors=sum(bool(r['error']) for r in group),robustness_score=score,robustness_level=level))
        for label,ws in [('equal',[.25]*4),('correctness_priority',[.15,.40,.15,.30]),('identity_priority',[.15,.20,.15,.50])]: weights.append(dict(scenario=scenario,method=method,arm=arm,weight_scheme=label,robustness_score=100*sum(a*b for a,b in zip(comps,ws))))
        for relation in sorted({r['relation'] for r in follow}):
         for kind in ['keyword','identifier','negative']:
          g=[r for r in follow if r['relation']==relation and r['kind']==kind]
          if g: byrel.append(dict(scenario=scenario,method=method,arm=arm,relation=relation,kind=kind,n=len(g),consistency_pct=100*mean([r['consistency'] for r in g]),exact_pct=100*mean([r['exact_correct'] for r in g]),mean_f1=mean([r['f1'] for r in g]),joint_pct=100*mean([r['joint_pass'] for r in g]),errors=sum(bool(r['error']) for r in g)))
        for kind in ['keyword','identifier','negative']:
         g=[r for r in follow if r['kind']==kind]; bykind.append(dict(scenario=scenario,method=method,arm=arm,kind=kind,n=len(g),consistency_pct=100*macro(g,'consistency'),exact_pct=100*macro(g,'exact_correct'),f1_pct=100*macro(g,'f1'),joint_pct=100*macro(g,'joint_pass')))
        for ft,count in sorted(Counter(r['failure_type'] for r in follow).items()): failures.append(dict(scenario=scenario,method=method,arm=arm,failure_type=ft,count=count))
        for act,count in sorted(Counter(r['repair_action'] for r in group).items()): repair_actions.append(dict(scenario=scenario,method=method,arm=arm,action=act,count=count))
    write_csv(res/'summary.csv',summary); write_csv(res/'by_transformation.csv',byrel); write_csv(res/'by_query_type.csv',bykind); write_csv(res/'failure_counts.csv',failures); write_csv(res/'score_weight_sensitivity.csv',weights); write_csv(res/'repair_actions.csv',repair_actions)
    deltas=[]
    for scenario in SCENARIOS:
     for method in METHODS:
      group={r['arm']:r for r in summary if r['scenario']==scenario and r['method']==method}
      for base in ['raw','normalize','greedy_catalog','exact_first_greedy']:
       # Pair identical underlying test cases for individual gains and regressions.
       br={(r['query_id'],r['relation']):r for r in rows if r['scenario']==scenario and r['method']==method and r['arm']==base and r['relation']!='BASE'}; cr={(r['query_id'],r['relation']):r for r in rows if r['scenario']==scenario and r['method']==method and r['arm']=='cwra' and r['relation']!='BASE'}
       assert br.keys()==cr.keys()
       deltas.append(dict(scenario=scenario,method=method,comparator=base,robustness_delta_pp=group['cwra']['robustness_score']-group[base]['robustness_score'],positive_f1_delta_pp=group['cwra']['positive_f1_pct']-group[base]['positive_f1_pct'],identity_delta_pp=group['cwra']['identity_pass_pct']-group[base]['identity_pass_pct'],incorrect_to_correct=sum(not br[k]['exact_correct'] and cr[k]['exact_correct'] for k in br),correct_to_incorrect=sum(br[k]['exact_correct'] and not cr[k]['exact_correct'] for k in br),n=len(br)))
    write_csv(res/'paired_improvements.csv',deltas)
    manifest=dict(seed=seed,python=platform.python_version(),sqlite=sqlite3.sqlite_version,unicode=unicodedata.unidata_version,products=len(products),core_products=sum(p.cohort=='core' for p in products),queries=len(queries),query_kinds=dict(Counter(q.kind for q in queries)),identity_pairs=len(pairs),unique_test_cases=sum(len(variants(q,colliding)) for q in queries),invariance_followups=sum(len(variants(q,colliding))-1 for q in queries),search_methods=len(METHODS),repair_arms=len(ARMS),catalog_scenarios=len(SCENARIOS),executions=executions,main_execution_rows=len(rows),identity_comparisons=len(sens),ambiguous_execution_rows=len(amb),data_origin='synthetic; no real-world observations',timing_measured=False)
    (res/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(manifest,indent=2)); return manifest

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--seed',type=int,default=20261212); p.add_argument('--output',type=Path,default=ROOT); args=p.parse_args(); run_study(args.seed,args.output)
