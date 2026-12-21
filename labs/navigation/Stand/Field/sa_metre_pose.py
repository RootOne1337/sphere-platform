"""One-metre search and sub-metre neighbourhood projection for adverse lighting."""
import sys
import time
import numpy as np
from contextlib import closing
from Field import digest,scale
from Field.sa_dense import record,features,STAMP,selected
from Field.sa_fold import Fold
from Field.sa_global import Global,search
from Field.sa_focus import plane,unique,order_set,LAT,MID,FINE,spaced,ring,grid
from Field.sa_separation import clear_body,confirm,volumes
from Field.sa_twins import twins,challenge
from Field.sa_landmarks import verify as objects
from Field.sa_relief import verify as relief

def channels(x):
    dark,mid,bright=np.percentile(x,[10.,50.,90.])
    if dark>38. and bright-dark<34.:return [('contrast',2),('contrast',0)]
    if mid<38.:return [('relief',0),('contrast',1)]
    return [('contrast',0),('relief',0)]

def prepare(bank,sw,limit=2):
    started=time.perf_counter()
    x=record(sw);r=features(x)
    data={};times={}
    for mode,zone in channels(x)[:limit]:
        t=time.perf_counter();label=mode+str(zone)
        votes,shift=bank.metre.evaluate(r[mode],mode,zone)
        data[label]=selected(bank.metre.eyes,votes,shift,600)
        times[label]=scale(time.perf_counter()-t)
    return data,dict(elapsed=scale(time.perf_counter()-started),kernels=times,
        photometry=[scale(z)for z in np.percentile(x,[10.,50.,90.])])

def ranking(scene,sw,proposals,src):
    leaders=[p[:72]for p in proposals.values()]
    pool=np.vstack([q[:360]for q in proposals.values()]+([src['iter3'][:82,:6]]if 'iter3'in src else []))
    pool=plane(scene,unique(pool,815))
    q,e,_=order_set(scene,sw,pool,144,LAT,2)
    leaders+= [q[:58],q[np.argsort(-e[:,3])[:35]],q[np.argsort(-e[:,5])[:24]]]
    pts=plane(scene,unique(np.vstack(leaders),252))
    u,w,_=order_set(scene,sw,pts,256,MID,1)
    first=np.vstack([u[:16],u[np.argsort(-w[:,3])[:12]],u[np.argsort(-w[:,5])[:8]],
                     *[p[:6]for p in proposals.values()]])
    base=spaced(first,30,.56)
    delta=ring(.334,True)
    # A strong sparse-map peak may be up to 2 m away even when the dense
    # channels agree on the neighbourhood. Search both spatial scales.
    coarse=src.get('bearings')
    extras=[grid(base,delta)]
    if coarse is not None and len(coarse):
        anchors=spaced(coarse,8,1.8,5.)
        extras.append(grid(anchors,ring(1.34,True)))
    options=plane(scene,np.vstack(extras))
    v,t,_=order_set(scene,sw,options,320,FINE[::2],1)
    sorted_rows=np.stack([v[np.argsort(-t[:,i])[:13]]for i in [0,3,5]],1)
    return spaced(np.vstack([sorted_rows.reshape(-1,6),u[:8]]),10,.47,3.)

class AllWeather(Global):
    def __init__(self,*,split=False,skyline=False):
        started=time.perf_counter()
        if split:
            from Field.sa_split_mesh import SplitRays
            from Field.sa_split_index import Overlay
            super().__init__(renderer=SplitRays)
        else:super().__init__()
        try:
            self.metre=Fold(context=self.shared.ctx,existing=self.deviceBytes,overlay=Overlay()if split else None,skyline=skyline)
            volumes()
            twins()
            self.deviceBytes+=self.metre.bytes
            self.init=scale(time.perf_counter()-started)
        except BaseException:
            self.close()
            raise
        print('whole atlas',self.deviceBytes,self.init,flush=True)
    def evidence(self,sw,out):
        if out.get('hold')and clear_body(out):confirm(self.scene,sw,out)
        if not out['accept']:objects(self.scene,sw,out)
        if not out['accept']:relief(self.scene,sw,out)
        if not out['accept']and self.metre.sky is not None:
            from Field.sa_contour import verify
            verify(self.scene,sw,out)
            if not out['accept']:
                from Field.sa_verge import verify as verge
                verge(self.scene,sw,out)
        if out.get('accept'):challenge(self.scene,sw,out)
    def supplement(self,sw):return prepare(self,sw)
    def rank(self,sw,data,src):return ranking(self.scene,sw,data,src)

class Restored(AllWeather):
    def __init__(self):super().__init__(split=True)

class Horizon(AllWeather):
    def __init__(self):super().__init__(split=True,skyline=True)
    def supplement(self,sw):
        from Field.sa_skyline import measured,query
        data,info=prepare(self,sw)
        t=time.perf_counter()
        scores,yaw=self.metre.sky.evaluate(query(measured(sw))[0])
        data['skyline']=selected(self.metre.eyes,scores,yaw,700)
        info.update(horizon=scale(time.perf_counter()-t),rebound=self.metre.rebound)
        return data,info
    def rank(self,sw,data,src):
        return ranking(self.scene,sw,{k:v for k,v in data.items()if k!='skyline'},src)

def warm(bank):
    from Field.sa_warm import prime
    prime(bank)
    started=time.perf_counter()
    test=np.random.default_rng(11607).normal(size=(16,192)).astype('f')
    response,yaw=bank.metre.evaluate(test)
    if not np.isfinite(response).all()or yaw.max()>=192:raise ValueError('GPU readiness failed')
    bank.init=scale(bank.init+time.perf_counter()-started)
    print('warm',bank.init,flush=True)
def diagnose(version,keys):
    from Field.sa_campaign import decide_case
    from Field.sa_benchmark import summarize
    with closing(AllWeather())as bank:
        warm(bank)
        for key in keys:decide_case(bank,key,version,search)
    return summarize(version,keys)
if __name__=='__main__':
    if sys.argv[1]=='paired':
        from Field.sa_paired import evaluate
        evaluate(sys.argv[2],search,AllWeather,dict(atlas=digest(STAMP)),warm)
    elif sys.argv[1]=='dev':diagnose(sys.argv[2],sys.argv[3:]or [f'hold-{k:02d}'for k in range(24)])
    else:raise ValueError('Use paired or dev')
