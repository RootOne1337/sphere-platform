"""Independent static terrain evidence for places with one large mesh or a sparse skyline.

Measure fixed, map-selected patches before any local feature search. A patch near
an object silhouette is included only when a majority of its neighbours have
similar depth. Displaced controls use the same camera and the same exposure.
"""
import cv2
import math
import numpy as np
from concurrent.futures import ThreadPoolExecutor
from Field import scale
from Field.sa_vision import gray,expose
from Field.sa_landmarks import unused
from Field.sa_structures import patches,DELTAS

def inspect(scene,sw,pose,w=512):
    ids=unused(sw)
    if len(ids)<5:return {}
    if len(ids)>10:ids=[ids[i]for i in np.rint(np.linspace(0,len(ids)-1,10)).astype(int)]
    frames,angles=sw.original
    eye=np.array(pose['eye'],'d');h=w*9//16
    def view(j):
        az=pose['heading']+angles[j]
        rgb,d,r=scene.view(eye,az,pose['pitch'],w=w,h=h,focal=sw.focal640*w/640.)
        # Discard nearby asphalt. A distant slope can be lower than the camera.
        mask=(d>5.)&(d<146.)&((r[:,:,2]*d>-.96)|((d>21.)&(r[:,:,2]>-.105)))
        mask&=np.abs(cv2.medianBlur(d.astype('f'),3)-d)<.09*d
        mask[:22]=mask[-22:]=False;mask[:,:32]=mask[:,-32:]=False
        if not mask.any():return
        g=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY).astype('f')
        a=cv2.GaussianBlur(g,(7,7),1.2)
        keys=cv2.goodFeaturesToTrack(a,430,.004,5.,mask=mask.astype('u1'),blockSize=5)
        if keys is None:return
        pixels=keys[:,0].astype(int)
        x,y=pixels.T
        b=expose(gray(cv2.resize(frames[j],(w,h),interpolation=cv2.INTER_AREA)))
        b=cv2.GaussianBlur(b.astype('f'),(7,7),1.)
        pa=patches(a,pixels)
        pb=patches(b,pixels[:,None,:]+DELTAS)
        c=np.einsum('ij,ikj->ik',pa,pb)
        q=d[y,x,None]*r[y,x]
        return q,c,np.full(len(q),j)
    if getattr(scene,'threads',1)>1:
        with ThreadPoolExecutor(max_workers=3)as workers:rows=[r for r in workers.map(view,ids)if r is not None]
    else:rows=[r for r in map(view,ids)if r is not None]
    if not rows:return {}
    q,c,k=map(np.concatenate,zip(*rows))
    # One observation per half-metre cube. Never select by observed similarity.
    _,sel=np.unique(np.floor(q/.5).astype('i'),axis=0,return_index=True)
    q=q[sel];c=c[sel];k=k[sel]
    z=np.linalg.norm(q,axis=1)
    y=np.arctan2(q[:,1],q[:,0])
    bins=np.floor((y-pose['heading'])*12/math.pi).astype(int)%24
    agree=(c[:,0]>=.76)&(c[:,0]-c[:,1:].max(1)>=.13)
    # A single long fence cannot score hundreds of votes in one direction.
    def count(mask):
        n=int(mask.sum())
        if not n:return dict(n=0)
        hits=agree&mask
        hist=np.bincount(bins[hits],minlength=24)
        score=c[mask].mean(0)
        points=np.unique(np.floor(q[hits]/4.).astype('i'),axis=0)
        return dict(n=n,agree=int(hits.sum()),fraction=scale(hits.sum()/n),sectors=int((hist>=3).sum()),
            limit=int(np.minimum(hist,8).sum()),views=len(np.unique(k[hits])),cells=len(points),
            margin=scale(score[0]-max(score[1:])),similarity=scale(score[0]))
    return dict(all=count(z>0.),near=count(z<=23.),far=count(z>23.),high=count(q[:,2]>-.88))

def steady(check):
    return bool(check and check['accepted'] and check['ratio']>=.964 and check['residual']<=.445
        and check['inliers']>=1950 and check['views']>=5 and check['sectors']>=10
        and np.linalg.norm(check['shift'][:3])<=.009 and max(abs(x)for x in check['shift'][3:])<=.0025)

def verify(scene,sw,out):
    h=out.get('hold');a=out.get('objects')
    if out.get('accept')or out.get('collision')or not h or not a:return
    if not steady(h['check'])or not steady(a['check'])or a['check']['residual']>.39:return
    if h['all']['ratio']<.96 or h['all']['spread']<10 or h['near']['agree']<1450:return
    if h['above']['agree']<24 or h['above']['spread']<2 or h['far']['agree']<15:return
    if h['above']['ratio']<.65 or h['far']['ratio']<.58 or (out['context'].get('total')or 0.)<.405:return
    from Field.sa_separation import competition
    pose=out['test']
    cmp=out.get('translations')or competition(scene,sw,pose)
    out['translations']=cmp
    delta=cmp['difference']
    if cmp['rank']!=1 or cmp['count']<36 or min(delta[0],delta[2],delta[3])<.05:return
    proof=inspect(scene,sw,pose)
    out['terrain']=proof
    if not proof:return
    u=proof['all'];v=proof['far']
    if u['agree']<60 or u['cells']<24 or u['views']<7 or u['sectors']<5 or u['limit']<32:return
    if v.get('agree',0)<30 or v['cells']<12 or v['sectors']<2:return
    if u['margin']<.10 or v['margin']<.04 or u['fraction']<.05:return
    # A weaker edge pattern needs a larger geographic margin. Good patch
    # agreement alone is inconclusive, especially for sub-metre displacements.
    if min(delta[0],delta[2],delta[3])<.09:
        if u['margin']<.19 or v['margin']<.15 or u['cells']<60 or u['sectors']<10:return
    pose['checks'].append(a['check'])
    out.update(accept=True,distinct='fixed patch agreement beyond the road')
