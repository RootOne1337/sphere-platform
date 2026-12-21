"""Verify projections and surface support with the original scalar and vector implementations."""
from Field.sa_checks import *
from Field.outer import Axis,road_nav
from Field.arc import Arc
from Field.sa_session import NATIVE

def test_bounds():
    class Deck:
        def levels(self,x,y):return [3.,0.]
    assert supported(Deck(),np.array([[2,2,.84999],[2,2,.85],[3,4,3.8],[5,4,2.1]])).tolist()==[True,False,True,False]
    for p in (np.array([[2.,np.inf,0.]]),np.ones((2,2))):
        try:supported(Deck(),p)
        except ValueError:pass
        else:raise AssertionError('Invalid support query was accepted')

def run(names):
    import psutil
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    test_bounds()
    rng=np.random.default_rng(20261220)
    out={}
    with road_nav() as mesh:
        prime(mesh)
        for name in names:
            d=read(NATIVE/f'{name}.json')
            path=Arc(d['path'])
            q=path.samples(8.7)
            ref=Axis(Arc(q))
            p=np.vstack([q,path.samples(.25)])
            p=np.vstack([p,p+rng.normal(size=p.shape)*[2.,2.,.8]])
            begin=time.perf_counter()
            expected=np.array([level(mesh,x)is not None for x in p])
            base=np.concatenate([np.stack(ref.audit(p[i:i+283,:2]),1)for i in range(0,len(p),283)])
            split=time.perf_counter()
            got=supported(mesh,p)
            fast=np.stack(lateral(ref,p),1)
            end=time.perf_counter()
            assert np.array_equal(expected,got)
            assert np.allclose(fast,base,rtol=0.,atol=1.e-10)
            assert np.array_equal(fast[:,0]<=0,base[:,0]<=0)
            out[name]=dict(points=len(p),hits=int(got.sum()),maxAbsError=float(abs(fast-base).max()),
                           reference=scale(split-begin),batch=scale(end-split))
            print(name,out[name],flush=True)
    return out

if __name__=='__main__':
    data=run(sys.argv[1:]or ['delivery-o','delivery-x','delivery-y','delivery-z'])
    print('Validated',sum(r['points']for r in data.values()))
