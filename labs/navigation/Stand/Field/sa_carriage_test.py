"""Height projection regression, including measured stop on the sloping zebra crossing."""
from Field.sa_carriage import seed,downhill,uphill,parked
from Field.sa_shuttle import local,Arc,NATIVE,closing
from Field.sa_recover import estimate
from Field.sa_separation import xy
from Field import read,save,scale,digest,SOURCE,RESULTS
import cv2
import numpy as np


class Surface:
    def __init__(self,gradient,step=0.):
        self.gradient=gradient
        self.step=step
    def sample(self,o,d):
        assert np.all(d==[0.,0.,-1.])
        return None,o[:,2]-o[:,0]*self.gradient-(o[:,1]>0.)*self.step


def synthetic():
    a=np.array([0.,0.,1.565]);b=np.array([.6,0.,1.565])
    road=Surface(-.19)
    assert np.allclose(downhill(road,a,b,0.,-.19),[.6,0.,1.451])
    assert np.allclose(seed(road,[a,b],0.),[1.565,1.451])
    assert np.allclose(a,[0.,0.,1.565])and np.allclose(b,[.6,0.,1.565])
    for unsafe in (Surface(-.19,.25),Surface(.81),Surface(-1.)):
        assert downhill(unsafe,a,b,0.,-.19)is None
    other=b+[0.,0.,2.8]
    assert np.allclose(parked(road,[other],0.)[0],other)
    assert downhill(road,a,b,0.,.19)is None
    assert downhill(road,a,other,0.,-.19)is None
    assert downhill(road,a,b*4,0.,-.19)is None
    rise=Surface(.19)
    assert np.allclose(uphill(rise,a,b,0.,.19),[.6,0.,1.679])
    bias=np.array([0.,0.,.05])
    assert np.allclose(uphill(rise,a+bias,b+bias,0.,.19),[.6,0.,1.718])
    for unsafe in (Surface(.19,.25),Surface(.81),Surface(-.19),Surface(0.)):
        assert uphill(unsafe,a,b,0.,.19)is None
    assert uphill(rise,a,b,0.,-.19)is None
    assert uphill(rise,other,b,0.,.19)is None
    assert uphill(rise,a,b*4,0.,.19)is None


def recorded(tag):
    a=NATIVE/'descent-b.json';b=NATIVE/'descent-b-rest.npz'
    doc=read(a)
    line=Arc(doc['path'])
    rec=doc['rows'][-1]
    s=rec['recoveryAt']['metres']
    eye=np.asarray(rec['eye'])
    hint=rec['inspection'][-1]
    with np.load(b)as images:frame=cv2.imdecode(images[images.files[-1]],1)
    results=[]
    with closing(local(line,threads=3))as scene:
        for rest in (False,True):
            check=estimate(scene,frame,eye,rec['yaw'],hint['yaw'],hint['travel'],
                            budget=1.07,line=line,s=s,rest=rest)
            if not check:raise AssertionError('No restart proposal')
            pos,h,detail=check
            results.append(dict(rest=rest,position=pos.tolist(),heading=h,proof=detail))
    # Read the physical camera for grading only after both estimates are fixed.
    v=np.asarray(doc['skeleton'])
    q=v[np.argmin(abs(v[:,0]-hint['t']))]
    for row in results:
        row.update(error=scale(xy(row['position'],q[13:16])))
        assert row['error']<.06
    reference=scale(line.at(s+hint['travel'])[2]+1.55)
    data=dict(input=digest(a),image=digest(b),source=digest(SOURCE/'sa_carriage.py'),
              plannedSeed=reference,actualAltitude=scale(q[15]),trials=results,
              scope='Two prior settings on one held frame. Verification at rest is still necessary before resuming.')
    if (RESULTS/f'summary-sa-carriage-{tag}.json').exists():raise FileExistsError(tag)
    save('sa-carriage-'+tag,data)
    print(reference,scale(q[15]),[(x['error'],x['proof']['search'])for x in results])


if __name__=='__main__':
    import sys
    synthetic()
    if len(sys.argv)==2:recorded(sys.argv[1])
