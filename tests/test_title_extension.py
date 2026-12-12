import unittest
from collections import Counter
from research import Product,Query
from title_extension import build_index,repair
class TestTitle(unittest.TestCase):
    def test_unique_repair(self):
        ps=[Product(i,'Coffee Table '+str(i),'','','') for i in range(2)]
        idx=build_index(ps,[Query('0','coffee table','keyword','')]); self.assertEqual(repair('coffeetable',idx,'title_cwra'),('coffee table','unique_supported_title_phrase'))
    def test_ambiguity_and_exact(self):
        idx={'ab12':Counter({'ab 12':4,'ab12':3})}
        self.assertEqual(repair('AB 12',idx,'title_cwra')[0],'AB 12')
        self.assertEqual(repair('a b12',idx,'title_cwra')[1],'abstain_ambiguous_title_phrase')
        self.assertEqual(repair('a b12',idx,'title_exact_first_greedy')[0],'ab 12')
    def test_no_candidate(self):
        self.assertEqual(repair('  no  candidate ',{},'title_cwra')[0],'no candidate')
