"""Estimate the map's angular signature from the current pixels.

Three read-only correlation banks remain on the device. Only additional query
vectors are transferred. An agreement of retrieval scores proposes a position
but cannot bypass any pose, ambiguity or collision check.
"""
from Field import *
from Field.sa_adapter import features,simulate,packed
from Field.sa_metre_pose import Horizon,selected
from Field.sa_focus import spaced,plane,grid,ring,FINE,order_set
from Field.sa_dense import polar,LOOK,WIDTH
from Field.sa_district_search import shortlist

MODEL=SOURCE/'appearance-v1.npz'
WEIGHTS='b6974cd3f134b642c26611a9777751def85763bb0fbed1524c9c60ab73809ab6'

def get_weights():
    if digest(MODEL)!=WEIGHTS:raise ValueError('Camera calibration changed')
    with np.load(MODEL,allow_pickle=False)as f:
        out=dict(f)
    if len(out)!=8 or any(x.dtype!=np.float32 or not np.isfinite(x).all()for x in out.values()):
        raise ValueError('Calibration format')
    return out

def observation(sw,state):
    x,covered=polar(*sw.original,sw.pitch,384,LOOK,sw.focal640)
    if covered.mean()<.975:raise ValueError('Insufficient azimuth data')
    raw=x[None]
    y=simulate(features(raw),state)
    return raw,y

def pool(scores,azimuths):
    # Compare standardized votes only on a common orientation. No heading
    # supplied by the controller or scene inventory is needed.
    z=[]
    for score in scores:
        ref=score[::67]
        z.append((score-ref.mean())/max(ref.std(),.01))
    sky,contrast,relief=z
    best=np.maximum(contrast,relief)
    angle=np.where(contrast>=relief,azimuths[1],azimuths[2])
    def same(a,b):
        d=np.abs(a.astype('i2')-b.astype('i2'))
        return np.minimum(d,WIDTH-d)<=4
    aligned=same(angle,azimuths[0])
    corroborate=same(azimuths[1],azimuths[2])
    value=(best+.4*np.minimum(contrast,relief).clip(min=0)*corroborate)*.75
    value+=.85*sky.clip(min=0)*aligned
    return value,angle

def mix(groups,n,radius=.56):
    ordered=[g[j]for j in range(n)for g in groups if j<len(g)]
    return spaced(ordered,n,radius,5.)

def local_details(scene,sw,groups,ordinary):
    # At dusk a row of apartment lights can overwhelm a whole-district
    # score. Rank small local differences before deciding which pose to refine.
    from Field.sa_axiscast import project,observed,LAT
    from Field.sa_focus import unique
    pool=np.vstack([groups[1][:520],ordinary[:520],groups[0][:110],groups[2][:96],groups[3][:96]])
    a=plane(scene,unique(pool,1342))
    n=96
    raw=project(scene,observed(sw,n,LAT),a,n,LAT,1)
    m=raw.reshape(-1,8)
    score=m[:,3]+.50*m[:,2]+.12*m[:,6]
    votes=np.stack([np.argsort(-v)[:24]for v in (score,m[:,3],m[:,0],m[:,6])],1).ravel()
    b=a[votes//3].copy()
    b[:,3]+=(votes%3-1)*math.tau/n
    b[:,4]=score[votes]
    return spaced(b,18,.84,4.)

def expand(scene,sw,groups):
    # Keep an explicit place for each modality before looking at map texture.
    stems=mix(groups,23,.88)
    seeds=plane(scene,grid(stems,ring(.73,True)))
    values,r,_=order_set(scene,sw,seeds,192,FINE[::2],2)
    mid=shortlist(values,r,15,.53)
    cloud=plane(scene,grid(mid,ring(.34,True)))
    v,t,_=order_set(scene,sw,cloud,288,FINE[::2],2)
    return shortlist(v,t,10,.39)

class Adaptive(Horizon):
    def __init__(self):
        self.state=get_weights()
        super().__init__()
    def calibrated(self,sw,stop):
        t=time.perf_counter()
        _,y=observation(sw,self.state)
        if stop.is_set():return
        c,r,sky=packed(y)
        seconds=scale(time.perf_counter()-t)
        m=self.metre
        scores=[];heads=[]
        for mode,vector in (('sky',sky),('contrast',c),('relief',r)):
            if stop.is_set():return
            if mode=='sky':a,b=m.sky.evaluate(vector[0])
            else:a,b=m.correlate(np.ascontiguousarray(vector[0].T,'f2'),mode)
            scores.append(a);heads.append(b)
        if stop.is_set():return
        votes,head=pool(scores,heads)
        groups=[selected(m.eyes,x,z,520)for x,z in [(votes,head),*zip(scores,heads)]]
        for x in groups:
            if not np.isfinite(x).all():raise ValueError('Non-finite proposal')
        return groups,dict(seconds=scale(time.perf_counter()-t),inference=seconds,peaks=[scale(x[0,4])for x in groups])
