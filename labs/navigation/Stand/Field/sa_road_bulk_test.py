import math,unittest
import numpy as np
from Field.arc import Arc
from Field.sa_road_bulk import axes,borders
from Field.lanes import level

class IrregularDeck:
    def levels(self,x,y):
        if x<1. or 9.<x<10.:return []
        if abs(y-1.6*math.cos(.5*x))>.75+(x%2)*.4:return []
        return [1.2,3.8] if x<6. else [1.2,3.1]

class CrossSections(unittest.TestCase):
    def test_exact_sampling(self):
        arc=Arc([[0.,2.,3.],[4.,-1.,2.],[10.,4.,3.7],[12.,4.,3.7]])
        t=np.linspace(0.,arc.total,193)
        p,n=axes(arc,t,1.3)
        h=np.array([arc.heading(s,1.3)for s in t])
        np.testing.assert_array_equal(p,[arc.at(s)for s in t])
        np.testing.assert_array_equal(n,np.c_[np.sin(h),-np.cos(h),np.zeros_like(t)])
        for sign,result in zip((-1.,1.),borders(IrregularDeck(),p,n),strict=True):
            expected=[]
            for point,normal in zip(p,n,strict=True):
                value=next((sign*r for r in (.84,.64,.42,.20,0.,-.25,-.5,-.75,-1.,-1.25,-1.5,-1.75)
                    if level(IrregularDeck(),point+normal*sign*r)is not None),-2.*sign)
                expected.append(value)
            np.testing.assert_array_equal(result,expected)
    def test_missing_support_keeps_the_denial(self):
        left,right=borders(IrregularDeck(),np.zeros((2,3)),np.zeros((2,3)))
        np.testing.assert_array_equal(left,[2.,2.])
        np.testing.assert_array_equal(right,[-2.,-2.])

if __name__=='__main__':unittest.main()
