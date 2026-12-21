"""Direct contrast-order evidence on withheld views of the supplied map.

The projected coordinates are immutable. Nearby pixels contribute counter-
examples, never adjustments. Select and deduplicate samples using only the
reference, so repeated camera coverage cannot multiply a favourable vote.
"""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import math
import cv2
import numpy as np
from Field import scale
from Field.sa_landmarks import unused
from Field.sa_vision import gray

DIRECTIONS=np.array([(1,0),(0,1),(1,1),(1,-1),(-1,0),(0,-1),(-1,1),(-1,-1)],'i')
# Compare both the centre and antipodal pixels on two annuli.
B=np.vstack([DIRECTIONS*i for i in (2,5)]+[DIRECTIONS[:4]*3]).astype('i')
A=np.vstack([np.zeros((16,2),'i'),-DIRECTIONS[:4]*3])
SHIFTS=np.array([(0,0),(-7,0),(7,0),(0,-6),(0,6),(-5,5),(5,-5)],'i')


@lru_cache(maxsize=4)
def grid(w,h):
    y,x=np.mgrid[15:h-15:5,16:w-16:5].reshape(2,-1).astype('i')
    return x,y


def ordering(im,x,y,noise):
    q=im[y[...,None]+A[:,1],x[...,None]+A[:,0]]-im[y[...,None]+B[:,1],x[...,None]+B[:,0]]
    return np.clip(q/noise,-1.,1.)


def project(scene,eye,az,pitch,focal,w,im,idx):
    h=w*9//16
    rgb,dist,ray=scene.view(eye,az,pitch,w=w,h=h,focal=focal*w/640.)
    x,y=grid(w,h)
    d=dist[y,x].astype('f')
    use=(d>=3.)&(d<=145.)&np.isfinite(d)
    if use.sum()<24:return
    x=x[use];y=y[use];d=d[use]
    ref=cv2.GaussianBlur(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY).astype('f'),(5,5),.99)
    camera=gray(cv2.resize(im,(w,h),interpolation=cv2.INTER_AREA))
    camera=cv2.GaussianBlur(camera.astype('f'),(5,5),.91)
    a=ordering(ref,x,y,3.8)
    power=np.sum(a*a,axis=-1)
    reliable=power>=6.5
    if reliable.sum()<12:return
    x=x[reliable];y=y[reliable];a=a[reliable]
    q=ray[y,x]*d[reliable,None]
    b=ordering(camera,x[:,None]+SHIFTS[:,0],y[:,None]+SHIFTS[:,1],1.25)
    norm=np.sqrt((.6+power[reliable,None])*(.9+np.einsum('ijk,ijk->ij',b,b)))
    scores=np.einsum('ijk,ik->ij',b,a)/norm
    return q,power[reliable],scores,np.full(len(q),idx)


def inspect(scene,sw,pose,w=384):
    frames,angles=sw.original
    ids=unused(sw)
    if len(ids)<5:return {}
    if len(ids)>9:ids=[ids[i]for i in np.rint(np.linspace(0,len(ids)-1,9)).astype(int)]
    eye=np.asarray(pose['eye'],'d')
    def one(j):
        return project(scene,eye,pose['heading']+angles[j],pose['pitch'],sw.focal640,w,frames[j],j)
    if getattr(scene,'threads',1)>=4:
        with ThreadPoolExecutor(max_workers=3)as workers:rows=[r for r in workers.map(one,ids)if r is not None]
    else:rows=[r for r in map(one,ids)if r is not None]
    if not rows:return {}
    q,p,a,k=map(np.concatenate,zip(*rows))
    # Resolve duplicate sightings by map contrast, before consulting the image.
    j=np.argsort(-p,kind='stable')
    _,i=np.unique(np.floor(q[j]/.42).astype('i'),axis=0,return_index=True)
    i=j[i]
    q,a,k=q[i],a[i],k[i]
    d=np.linalg.norm(q,axis=1)
    az=np.floor((np.arctan2(q[:,1],q[:,0])-pose['heading'])*12/math.pi).astype(int)%24
    unique=(a[:,0]>.585)&(a[:,0]>a[:,1:].max(1)+.09)
    def score(sel):
        n=int(sel.sum())
        if not n:return dict(n=0)
        hits=np.flatnonzero(sel&unique)
        m=a[sel].mean(0)
        # One good direction cannot hide weak observations behind the camera.
        votes=np.bincount(az[hits],minlength=24)
        return dict(n=n,agree=len(hits),fraction=scale(len(hits)/n),
            margin=scale(m[0]-max(m[1:])),mean=scale(m[0]),
            views=len(np.unique(k[hits])),sectors=int((votes>=3).sum()),
            limit=int(votes.clip(max=10).sum()),cells=len(np.unique(np.floor(q[hits]/2.).astype('i'),axis=0)))
    return dict(all=score(d>0.),close=score(d<8.),mid=score((d>=8.)&(d<25.)),
            far=score(d>=25.),raised=score((d>5.)&(q[:,2]>-.83)),
            upper=score((d>12.)&(q[:,2]>.85)))

def supported(z):
    if not z:return False
    a,b,c,d,e=(z[k]for k in ('all','close','mid','far','raised'))
    if a.get('agree',0)<380 or a['views']<6 or a['sectors']<15 or a['margin']<.13:return False
    if a['cells']<140 or a['limit']<130 or a['fraction']<.10:return False
    if b.get('agree',0)<95 or b['sectors']<11 or b['cells']<22 or b['margin']<.23:return False
    if c.get('agree',0)<95 or c['sectors']<10 or c['cells']<42 or c['margin']<.055:return False
    # Require a second depth or a raised surface. A flat patch of grass or
    # the periodic bitumen immediately below the lens cannot certify a pose.
    deep=d.get('agree',0)>=60 and d['sectors']>=7 and d['cells']>=45 and d['margin']>=.055
    vertical=e.get('agree',0)>=85 and e['sectors']>=7 and e['cells']>=38 and e['margin']>=.10
    return bool(deep or vertical)


def verify(scene,sw,out):
    if out.get('accept')or out.get('collision')or out.get('twins'):return
    hold=out.get('hold')or{}
    t=out['test']
    q=t['checks'][-1]
    if not(q and t['accepted']and q['inliers']>=1750 and q['ratio']>=.90 and q['residual']<=.40):return
    if q['views']<5 or q['sectors']<8 or np.linalg.norm(q['shift'][:3])>.012:return
    v=hold.get('check')
    if not(v and v['accepted']and v['inliers']>=1600 and v['ratio']>=.87 and v['residual']<=.49):return
    if v['views']<5 or v['sectors']<8 or np.linalg.norm(v['shift'][:3])>.014:return
    if hold['near']['agree']<1700 or hold['near']['ratio']<.94 or hold['near']['spread']<8:return
    if (out.get('context',{}).get('total')or 0.)<.37:return
    from Field.sa_separation import clear_body,competition
    if not clear_body(out):return
    cmp=out.get('translations')or competition(scene,sw,t)
    out['translations']=cmp
    if cmp['rank']!=1 or cmp['count']<36:return
    evidence=inspect(scene,sw,t)
    out['ordering']=evidence
    if supported(evidence):out.update(accept=True,distinct='fixed multiscale order on withheld views')
