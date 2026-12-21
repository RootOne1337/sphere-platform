"""Verify the foreground when poor visibility removes the horizon.

The handrail, verge, pavement and bank may point in different directions.
Compare fixed patches on sloped and level surfaces without a photometric fit.
A flat repeating road alone cannot pass this test.
"""
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import math,cv2
from Field import scale
from Field.sa_landmarks import unused
from Field.sa_vision import gray
from Field.sa_structures import patches,DELTAS


def observe(scene,sw,pose,w=448):
    frames,angles=sw.original
    ids=unused(sw)
    if len(ids)<5:return {}
    if len(ids)>9:ids=[ids[i]for i in np.rint(np.linspace(0,len(ids)-1,9)).astype(int)]
    eye=np.asarray(pose['eye'],'d')
    h=w*9//16
    def view(j):
        az=pose['heading']+angles[j]
        rgb,d,r=scene.view(eye,az,pose['pitch'],w=w,h=h,focal=sw.focal640*w/640.)
        d=d.astype('f')
        mask=(d>2.65)&(d<39.)&(r[:,:,2]*d<2.8)
        mask[:22]=mask[-22:]=False
        mask[:,:32]=mask[:,-32:]=False
        # Reject silhouettes so geometry is measured on the visible surface.
        mask&=(cv2.dilate(d,None)-cv2.erode(d,None))<.17*d
        a=cv2.GaussianBlur(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY).astype('f'),(5,5),.91)
        keys=cv2.goodFeaturesToTrack(a,840,.002,5.,mask=mask.astype('u1'),blockSize=5)
        if keys is None:return
        pixels=keys[:,0].astype(int)
        x,y=pixels.T
        b=gray(cv2.resize(frames[j],(w,h),interpolation=cv2.INTER_AREA))
        # Smooth before local normalisation. Retain the noise floor on dark grass.
        b=cv2.GaussianBlur(b.astype('f'),(5,5),.85)
        b=np.log(6.+b)*162.
        pa=patches(a,pixels)
        pb=patches(b,pixels[:,None,:]+DELTAS)
        c=np.einsum('ij,ikj->ik',pa,pb)
        q=r[y,x]*d[y,x,None]
        def p(dx,dy):return r[y+dy,x+dx]*d[y+dy,x+dx,None]
        n=np.cross(p(1,0)-p(-1,0),p(0,1)-p(0,-1))
        n/=np.linalg.norm(n,axis=1,keepdims=True).clip(min=1.e-6)
        n[n[:,2]<0]*=-1.
        return q,n,c,np.full(len(q),j)
    if getattr(scene,'threads',1)>1:
        with ThreadPoolExecutor(max_workers=3)as workers:rows=[z for z in workers.map(view,ids)if z is not None]
    else:rows=[z for z in map(view,ids)if z is not None]
    if not rows:return {}
    q,n,c,k=map(np.concatenate,zip(*rows))
    _,i=np.unique(np.floor(q/.35).astype('i'),axis=0,return_index=True)
    q,n,c,k=q[i],n[i],c[i],k[i]
    norm=np.linalg.norm(q,axis=1)
    bins=np.floor((np.arctan2(q[:,1],q[:,0])-pose['heading'])*12/math.pi).astype(int)%24
    agree=(c[:,0]>=.75)&(c[:,0]-c[:,1:].max(1)>=.16)
    def count(mask):
        total=int(mask.sum())
        if not total:return dict(n=0)
        hits=mask&agree
        hist=np.bincount(bins[hits],minlength=24)
        sc=c[mask].mean(0)
        return dict(n=total,agree=int(hits.sum()),fraction=scale(hits.sum()/total),
            limit=int(np.minimum(hist,8).sum()),sectors=int((hist>=3).sum()),views=len(np.unique(k[hits])),
            cells=len(np.unique(np.floor(q[hits]/2.).astype('i'),axis=0)),similarity=scale(sc[0]),
            margin=scale(sc[0]-max(sc[1:])))
    # Difference from the most common nearby road normal rather than absolute height.
    close=(norm<6.)&(n[:,2]>.85)
    if close.sum()<24:return {}
    base=np.median(n[close],axis=0)
    base/=np.linalg.norm(base)
    height=np.median(q[close]@base)
    slant=((n@base)<.9848)&(np.abs(q@base-height)>.14)
    raised=(q@base-height>.27)&(norm>4.)
    v=count(norm>0.)
    return dict(all=v,slanted=count(slant),raised=count(raised),road=count(~slant&~raised),
        further=count(norm>=9.),upper=count(q[:,2]>-.90),distance=scale(-height))


def supported(v):
    if not v or not 1.33<=v['distance']<=2.10:return False
    a,r,s,b,d=(v[k]for k in ('all','road','slanted','raised','further'))
    if a['agree']<200 or a['cells']<50 or a['views']<6 or a['sectors']<12 or a['margin']<.28:return False
    if r.get('agree',0)<105 or r['margin']<.23:return False
    if d.get('agree',0)<25 or d['cells']<15 or d['sectors']<4 or d['margin']<.16:return False
    bank=s.get('agree',0)>=32 and s['cells']>=12 and s['sectors']>=5 and s['margin']>=.18
    objects=b.get('agree',0)>=20 and b['cells']>=4 and b['sectors']>=2 and b['margin']>=.20
    return bool(bank or (objects and d['sectors']>=8 and d['agree']>=80 and d['margin']>=.27))


def firm(r):
    return bool(r and r['accepted']and r['sectors']>=10 and r['views']>=5 and
        r['ratio']>=.88 and r['inliers']>=2000 and r['residual']<=.43 and
        np.linalg.norm(r['shift'][:3])<.006 and max(map(abs,r['shift'][3:]))<.0019)


def verify(scene,sw,out):
    if out.get('accept')or out.get('collision')or out.get('twins'):return
    a,h=out.get('objects')or{},out.get('hold')or{}
    if not firm(a.get('check'))or not firm(h.get('check')):return
    if h['near']['agree']<1900 or h['near']['ratio']<.97 or h['near']['spread']<8:return
    if a['models']<2 or a['count']<60 or a['spread']<3 or a['rare']<1:return
    if (out.get('context',{}).get('total')or 0.)<.37:return
    from Field.sa_separation import competition,clear_body
    if not clear_body(out):return
    cmp=out.get('translations')or competition(scene,sw,out['test'])
    out['translations']=cmp
    d=cmp['difference']
    if cmp['rank']!=1 or cmp['count']<36 or min(d[0],d[2],d[3])<.055:return
    v=observe(scene,sw,out['test'])
    out['verge']=v
    if not supported(v):return
    if min(a['check']['ratio'],h['check']['ratio'])<.95:
        # Demand a separate band of occluding geometry for weaker landmark fits.
        from Field.sa_contour import inspect,support
        q=out.get('contours')or inspect(scene,sw,out['test'])
        out['contours']=q
        if not support(q,min(d[0],d[2],d[3])):return
    out.update(accept=True,distinct='non-planar verge and fixed foreground patches')
