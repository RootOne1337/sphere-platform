import unittest
from unittest.mock import patch
import numpy as np
from Field.sa_geometry import indices
from Field.sa_landmarks import unused
from Field.sa_normals import agrees,leads,verify
from Field.sa_normal_search import active,search

class Normals(unittest.TestCase):
    def noisy(self):
        return dict(n=1280,gap=.20,hits=380,sectors=19,cells=120,views=8,rate=.14)
    def test_support(self):
        e={k:self.noisy() for k in ('all','mid','raised')}
        self.assertTrue(agrees(e))
        self.assertFalse(agrees({}))
        for key in e:
            for field in ('gap','hits','sectors','cells','views'):
                altered={**e,key:dict(e[key],**{field:0})}
                self.assertFalse(agrees(altered))
        self.assertFalse(agrees({**e,'all':dict(e['all'],rate=.018)}))
    def test_competing_blocks(self):
        fresh=dict(count=45,rank=1,difference=[.085,-.004,.074,.098])
        self.assertTrue(leads(fresh))
        self.assertFalse(leads(dict(fresh,rank=2)))
        self.assertFalse(leads(dict(fresh,count=33)))
        for k in (0,2,3):
            for low in (0.,.02,np.nan):
                margins=fresh['difference'].copy()
                margins[k]=low
                self.assertFalse(leads(dict(fresh,difference=margins)))
    def test_veto(self):
        for k in ('accept','collision','twins'):
            result={k:True}
            verify(None,None,result)
            self.assertEqual(result,{k:True})
    def test_orders(self):
        for n in (16,18,21,22,25):
            for turn in (-1,1):
                sw=type('Sweep',(),dict(original=([None]*n,turn*np.arange(n)*np.pi*2./n)))
                used=set(indices(sw))|set(indices(sw,phase=.5))
                free=set(unused(sw))
                self.assertFalse(free&used)
                self.assertEqual(len(free|used),n)
    def test_no_history(self):
        def error(*args):
            active.get()[1].append(6)
            raise ValueError('end')
        with patch('Field.sa_normal_search.baseline',side_effect=error):
            self.assertRaises(ValueError,search,None,None)
        self.assertIsNone(active.get())
        with patch('Field.sa_normal_search.baseline',side_effect=lambda *a:list(active.get()[1])):
            self.assertEqual(search(None,None),[])
        self.assertIsNone(active.get())

if __name__=='__main__':unittest.main()
