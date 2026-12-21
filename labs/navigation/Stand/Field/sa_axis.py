"""Account for the junction and the whole right carriageway in addition to the outer lane."""
from Field.sa_session import NATIVE
from Field.outer import *
from Field import *
import re

def inspect(name,*,expected=None):
    if not re.fullmatch('[a-z0-9-]+',name):raise ValueError(name)
    path=NATIVE/(name+'.json');data=read(path)
    if expected is None:expected=read(RESULTS/f'summary-sa-{name}.json')['trace']
    if digest(path)!=expected:raise ValueError('Trace mismatch')
    from Field.sa_roads import audit
    with road_nav()as nav:r,survey=audit(data,nav)
    end=data.get('dismount',math.inf)
    s=np.array([v for v in data['skeleton']if v[0]>=data['transition']and v[0]<end and v[11]])
    a=np.zeros((len(s),11));a[:,1:3]=s[:,2:4];a[:,4]=s[:,8];a[:,0]=s[:,0]
    dd=np.r_[0,np.linalg.norm(np.diff(a[:,1:3],axis=0),axis=1)]
    a[:,7]=np.cumsum(dd)
    a[:,5]=np.gradient(a[:,7])/np.gradient(a[:,0]).clip(.01)
    a[:,6]=np.gradient(np.unwrap(a[:,4]))/np.gradient(a[:,0]).clip(.01)
    for t,key,state in data['keys']:
        if key in ['a','d']:a[s[:,0]>=t,10]=state*(1 if key=='a'else-1)
    ref=Arc(r['road']);axis=Axis(ref)
    from Field.sa_passage import Passage
    projector=Passage(axis,a[:,1:3])
    shape=axis_score(ref,a,projector=projector)
    side=np.c_[np.sin(a[:,4]),-np.cos(a[:,4])]
    fwd=np.c_[np.cos(a[:,4]),np.sin(a[:,4])]
    points=[a[:,1:3]+x*side+y*fwd for x in (-HALF,0.,HALF)for y in (-BIKE['size'][1]/2,0,BIKE['size'][1]/2)]
    chunks=[projector(axis,p)for p in points]
    dist,st=[np.hstack([p[i]for p in chunks]).reshape(9,-1) for i in [0,1]]
    u=survey['s']
    indices=np.clip(np.rint((st-u[0])/(u[1]-u[0])).astype(int),0,len(u)-1)
    known=survey['centerKnown'][indices]
    clear=dist-survey['axis'][indices]
    j=np.where(known,clear,np.inf).min(0)
    full=known.all(0);available=known.any(0)
    critical=int(np.argmin(j))
    entry=None
    if np.isfinite(j[critical]):
        entry=dict(metres=scale(j[critical]),t=scale(s[critical,0]),chainage=scale(a[critical,7]),
                   lane=scale(st[4,critical]),allMarkersVisible=bool(full[critical]))
    lanes=dict(fullySeen=scale(dd[full].sum()),partlySeen=scale(dd[available&~full].sum()),
          none=scale(dd[~available].sum()),overlap=scale(dd[j<=0].sum()),minimum=entry)
    return dict(id=name,trace=digest(path),metres=scale(dd.sum()),graph=shape,centrePaint=lanes,
                envelope=[scale(2*HALF),scale(BIKE['size'][1])],
                limitations='Engine observer only. Driver centre, approximate rectangular scooter footprint without lean. Graph axis and measured centre paint peaks are distinct. Line width, slip, dynamic traffic and lane legality are not verified.')

if __name__=='__main__':
    for name in sys.argv[1:]:
        data=inspect(name)
        save('sa-axis-'+name,data)
        print(name,data['graph']['bodyOverlap'],data['centrePaint'],flush=True)
