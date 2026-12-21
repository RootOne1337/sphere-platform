"""Learn the closed-course scooter's steering latency from keys and camera estimates.

The inputs never include an engine pose or evaluator. Validation on disjoint
trips measures prediction with logged actions, not success of a new policy.
"""
import numpy as np
from Field import *
from Field.sa_session import NATIVE

LEARN='i l o p u v w y z'.split()
HELD='x aa ab'.split()
DT=.06
PAST=8
FUTURE=5
HORIZON=DT*FUTURE

def inputs(events):
    prior=[]
    for t,k,on in events:
        if k not in ('a','d'):continue
        prior.append((t,(1. if k=='a'else-1.)*float(on)))
    if not prior:return np.array([-.1]),np.array([0.]),np.array([0.])
    t,u=np.asarray(prior).T
    return t,u,np.cumsum(np.r_[0.,np.diff(t)*u[:-1]])

def history(times,events,*,cut=None):
    """Signed steering duty in bins, relative to the camera frame."""
    t,u,integral=events
    z=times[:,None]+np.arange(-PAST,FUTURE+1)*DT
    if cut is not None:z=np.minimum(z,cut[:,None])
    i=np.searchsorted(t,z,side='right')-1
    value=np.where(i>=0,integral[i]+(z-t[i])*u[i],0.)
    return np.diff(value,axis=1)/DT

def features(speed,rot,actions):
    v=np.clip((speed-5.)/2.5,-1.,1.4)[:,None]
    x=np.c_[rot,actions]
    return np.hstack((x,x*v,x*(v*v),x*abs(rot[:,None]).clip(0,1.6)))

def load(name):
    d=read(NATIVE/f'delivery-{name}.json')
    a=[q for q in d['rows']if q.get('accepted')and 's'in q]
    if not a:raise ValueError(name)
    t,yaw,speed,rate,lag=np.array([[r[k]for k in ('t','yaw','speed','turn','lag')]for r in a]).T
    keep=np.r_[True,np.diff(t)>.0001]
    t,yaw,speed,rate,lag=(q[keep]for q in(t,yaw,speed,rate,lag))
    if np.min(np.diff(t))<=0:raise ValueError('Non-monotonic camera')
    events=inputs([q for q in d['keys']if t[0]-.05<=q[0]<=t[-1]+.2])
    yaw=np.unwrap(yaw)
    total=history(t,events);cut=history(t,events,cut=t+lag)
    delta=np.interp(t+HORIZON,t,yaw)-yaw
    adequate=(np.interp(t+HORIZON,t,np.maximum(np.diff(t,prepend=t[0]),np.diff(t,append=t[-1])))<.17)
    adequate&=(speed>=2.8)&(speed<10.)&(lag<=.14)&(t+HORIZON<t[-1])
    active=adequate&((np.abs(total).sum(axis=1)>.25)|(abs(rate)>.12))
    idle=active&(abs(total-cut).max(axis=1)<.06)
    return dict(name=name,speed=speed,rate=rate,lag=lag,actions=total,target=delta,
                features=features(speed,rate,total),active=active,idle=idle,cut=cut,t=t)

def fit(trips):
    x=np.vstack([q['features'][q['active']]for q in trips])
    target=np.concatenate([q['target'][q['active']]for q in trips])
    weight=np.ones(len(x))
    penalty=np.repeat([1.5,4.,7.,6.],1+PAST+FUTURE)
    for _ in range(7):
        a=x.T*weight
        b=np.linalg.solve(a@x+np.diag(penalty),a@target)
        weight=np.minimum(1.,.04/np.maximum(abs(x@b-target),1e-8))
    return b

def report(d,b):
    prediction=d['features']@b
    neutral=features(d['speed'],d['rate'],d['cut'])@b
    base=(.25+d['lag'])*d['rate']
    def absolute(idx,y):
        return stats(np.rad2deg(abs(d['target'][idx]-y[idx])))
    i=d['idle'];a=d['active']
    return dict(id=d['name'],active=int(a.sum()),released=int(i.sum()),logged=absolute(a,prediction),
                free=absolute(i,neutral),previous=absolute(i,base))

def prepare():
    train=list(map(load,LEARN))
    b=fit(train)
    rows=[report(load(name),b)for name in HELD]
    print('coefficients',np.round(b.reshape(4,-1)[0],4))
    for q in rows:print(q,flush=True)
    return dict(coefficients=b.tolist(),seconds=HORIZON,training=LEARN,held=rows,source=digest(SOURCE/'sa_response.py'),
        evidence={k:digest(NATIVE/f'delivery-{k}.json')for k in LEARN+HELD},
        limits='Predicted change in camera yaw over 300 ms. Replayed actions on different trips. Rows with another action after release are excluded only for neutral-steering error. No access to simulator pose.')

if __name__=='__main__':save('sa-response',prepare())
