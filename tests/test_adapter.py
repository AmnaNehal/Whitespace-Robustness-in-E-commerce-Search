import unittest,tempfile,sqlite3,csv,json
from pathlib import Path
from run_wands import run,quality,IndexedSearch,load
from research import Search,Product,noisy_name

class TestAdapter(unittest.TestCase):
    def test_unjudged(self):
        self.assertEqual(quality({1,2},{1:'exact'},''),(1,1,1))
        self.assertEqual(quality({2},{1:'exact'},''),(None,0,0))
        self.assertEqual(quality({1,2},{1:'exact',2:'partial'},'',True),(1,1,1))
    def test_optimized_equivalence(self):
        ps=[Product(1,'Coffee Table','Coffee Tables','','test'),Product(2,'Coffee\tTable','Coffee Tables','','test'),Product(3,'Coffee  Table','Coffee Tables','','test'),Product(4,'Tables Coffee','Coffee Tables','','test')]
        db=sqlite3.connect(':memory:')
        for sc in ('clean','noisy_catalog'):
            old=Search(db,ps,sc); new=IndexedSearch(db,ps,sc)
            for m in ('S5','S6'):
                for q in ('coffee table',' coffee','coffee  table','coffee\ttable','coffee\u00a0table','', 'tables'):
                    self.assertEqual(old.run(m,q),new.run(m,q))
        db.close()
    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); data=root/'fixture'; data.mkdir()
            def write(name,header,rows):
                with (data/name).open('w',newline='',encoding='utf-8') as f:
                    w=csv.writer(f,delimiter='\t'); w.writerow(header); w.writerows(rows)
            write('product.csv',['product_id','product_name','product_class'],[(1,'Coffee Table','Coffee Table'),(2,'Table with Coffee Finish','Coffee Table'),(3,'Coffee Tables','Coffee Table'),(4,'Bed Frame','Bed Frame'),(5,'Coffee Cup','Coffee Cup')])
            write('query.csv',['query_id','query','query_class'],[(0,'coffee table','Coffee Table'),(1,'bed frame','Bed Frame')])
            write('label.csv',['id','query_id','product_id','label'],[(0,0,1,'Exact'),(1,0,2,'Partial'),(2,0,4,'Irrelevant'),(3,1,4,'Exact'),(4,1,1,'Irrelevant')])
            with self.assertRaises(ValueError): load(data)
            run(data,root/'results',True)
            result=json.loads((root/'results/manifest.json').read_text()); self.assertEqual(result['data_origin'],'TEST FIXTURE, NOT REAL WANDS'); self.assertEqual(result['logical_search_executions'],1500); self.assertEqual(result['integrity'],'ok')
            with (root/'results/summary.csv').open() as f: rows=list(csv.DictReader(f)); self.assertEqual(len(rows),180)
if __name__=='__main__': unittest.main()
