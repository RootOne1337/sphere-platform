"""Regression tests for a shared inbound and outbound centreline."""
import unittest
import numpy as np
from Field.arc import Arc
from Field.sa_checks import samples,lateral
from Field.axis_audit import Axis
from Field.sa_passage import Passage

class TestPassage(unittest.TestCase):
    def setUp(self):
        ref=Arc([[0,0,0],[70,0,0],[110,0,0],[110,60,0],[70,60,0],[70,0,0],[0,0,0]])
        self.axis=Axis(ref)
        self.trace=samples(Arc([[2,-2,0],[112,-2,0],[112,62,0],[68,62,0],[68,2,0],[2,2,0]]),.4)
    def test_return_and_body(self):
        a,p=self.axis,self.trace
        route=Passage(a,p,complete=True)
        probes=np.vstack([p+[0,v,0] for v in [-.42,0,.42]])
        side,s=route(a,probes)
        d=side.reshape(3,-1)
        self.assertAlmostEqual(d[0,0],2.42)
        self.assertAlmostEqual(d[0,-1],1.58)
        self.assertGreater(s[-1],a.s[-2])
        self.assertGreater(np.min(d[:,p[:,0]<53]),1.5)
        self.assertLess(np.min(lateral(a,p)[0]),-1.)
        self.assertLess(np.max(abs(np.diff(route.cursor))),12.)
    def test_wrong_side_even_on_return(self):
        a,p=self.axis,self.trace.copy()
        bad=(p[:,0]>12)&(p[:,0]<37)&(p[:,1]==2.)
        p[bad,1]=-2.
        route=Passage(a,p,complete=True)
        d,s=route(a,p)
        self.assertGreater(bad.sum(),48)
        self.assertTrue(np.all(d[bad]<-1.99))
        self.assertTrue(np.all(s[bad]>a.s[-2]))
        ii=np.flatnonzero(bad)
        self.assertTrue(np.allclose(route(a,p[ii],take=ii)[0],d[bad]))
    def test_missing_part(self):
        a,p=self.axis,self.trace
        self.assertRaises(ValueError,Passage,a,np.vstack([p[:124],p[304:]]))
        self.assertRaises(ValueError,Passage,a,p[:120],complete=True)
        self.assertRaises(ValueError,Passage,a,p*np.nan)
        self.assertRaises(ValueError,Passage(a,p),a,p[::3])
    def test_simple_road_is_unchanged(self):
        a=Axis(Arc([[0.,0.,0.],[100.,0.,0.],[110.,20.,0.]]))
        p=self.trace[:140]
        self.assertTrue(np.array_equal(Passage(a,p)(a,p),lateral(a,p)))
if __name__=='__main__':unittest.main()
