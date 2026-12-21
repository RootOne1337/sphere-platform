"""Direct, unshifted appearance check on separated structures in real video.

The map selects textured corners. No part of the observed image is used to
choose their coordinates or to slide a patch towards a better match.
"""
from Field import *
from Field.refine import gray
import cv2

DELTAS=np.array([(0,0),(-11,0),(11,0),(0,-11),(0,11),(-21,0),(21,0)],int)

def patches(g,loc):
    # A low-pass stencil reduces differences in antialiasing and colour.
    d=np.arange(-8,9,2)
    a=g[loc[...,1,None,None]+d[:,None],loc[...,0,None,None]+d]
    a=a.reshape(*loc.shape[:-1],-1)
    a-=a.mean(-1,keepdims=True)
    return a/np.maximum(np.linalg.norm(a,axis=-1,keepdims=True),18.)

def observe(scene,im,eye,az,pitch,focal,w=448):
    h=w*9//16
    f=focal*w/640
    rgb,depth,rays=scene.view(eye,az,pitch,w=w,h=h,focal=f)
    synthetic=cv2.GaussianBlur(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY).astype('f'),(7,7),1.25)
    r=640./w
    mapper=np.float32([[r,0,-.4],[0,r,-9.5]])
    q=cv2.warpAffine(gray(im),mapper,(w,h),flags=cv2.INTER_LINEAR|cv2.WARP_INVERSE_MAP)
    observed=cv2.GaussianBlur(q.astype('f'),(7,7),1.)
    # Exclude ground, sky and silhouettes without trusting their drawn outlines.
    v=(depth>3.5)&(depth<145.)&(depth*rays[:,:,2]>-.90)
    v&=(cv2.dilate(depth,None)-cv2.erode(depth,None))<.12*depth
    v[:22]=v[-22:]=False;v[:,:32]=v[:,-32:]=False
    pts=cv2.goodFeaturesToTrack(synthetic,450,.012,6,blockSize=5,mask=v.astype('u1')*255)
    if pts is None:return
    loc=pts[:,0].astype(int)
    a=patches(synthetic,loc);b=patches(observed,loc[:,None]+DELTAS)
    scores=np.einsum('ij,ikj->ik',a,b)
    x,y=loc.T
    d=depth[y,x];directions=rays[y,x]
    p=directions*d[:,None]
    _,check,obj=scene.trace(np.broadcast_to(eye,p.shape),directions)
    keep=(obj>=0)&(abs(check-d)<np.maximum(.05,d*.005))
    return p[keep],obj[keep],scores[keep]

def evidence(scene,sw,pose,w=448):
    rows=[]
    eye=np.asarray(pose['eye'],'d')
    for j in range(len(sw.client)):
        pitch=pose['pitch']+float(sw.pitchByFrame[j])-sw.pitch
        trial=observe(scene,sw.client[j],eye,pose['az']+sw.angles[j],pitch,sw.focal640,w)
        if trial is None:continue
        pos,obj,scores=trial
        rows.append((pos,obj,scores,np.full(len(pos),j)))
    if not rows:return {}
    p,obj,c,k=map(np.concatenate,zip(*rows))
    if not len(p):return {}
    hold=np.array([min(abs(angle(y-sw.angles[i]))for i in pose['fit'])>=math.radians(11.)
                   for y in sw.angles])
    positive=(c[:,0]>=.77)&(c[:,0]>=c[:,1:].max(1)+.14)
    # Vote once per half-metre cube in one placed object. Keep first observation,
    # even if a later image would have made this patch more favourable.
    _,ids=np.unique(np.c_[obj,np.floor(p/.5).astype('i')],axis=0,return_index=True)
    active=ids[positive[ids]]
    agree=np.bincount(obj[active],minlength=len(scene.model))
    total=np.bincount(obj[ids],minlength=len(scene.model))
    firmly=(agree>=4)&(agree>=.35*total)
    valid=active[firmly[obj[active]]]
    static=np.flatnonzero(firmly)
    angles=np.arctan2(p[valid,1],p[valid,0])
    coverage=np.bincount(np.floor(angles*6/math.pi).astype(int)%12)
    far=np.linalg.norm(p,axis=1)>18.
    per=[]
    for i in range(len(sw.client)):
        mask=(k==i)
        n=int(mask.sum());ok=int((mask&positive).sum())
        per.append(dict(id=i,held=bool(hold[i]),count=n,agree=ok,rate=scale(ok/max(n,1))))
    return dict(corners=len(ids),agree=len(active),count=len(valid),ratio=scale(len(active)/len(ids)),
                instances=len(static),families=len(np.unique(scene.model[static])),blocks=int((coverage>=6).sum()),
                far=int(far[valid].sum()),capped=int(np.minimum(12,agree[static]).sum()),
                similarity=scale(np.mean(c[ids,0])),control=scale(np.mean(c[ids,1:],axis=0).max()),views=per)

def stable(row):
    if not row['finished']or len(row['trace'])!=4:return False
    for z in row['trace'][-2:]:
        if z['ratio']<.76 or z['residual']>.80 or z['inliers']<220 or z['sectors']<3 or z['spread']<.1:return False
    return bool(np.linalg.norm(z['shift'][:3])<=.035)

def trusted(a,frames):
    if not a:return False
    if a['families']<3 or a['instances']<3 or a['blocks']<2:return False
    if a['count']<35 or a['capped']<27 or a['far']<15 or a['ratio']<.10:return False
    if a['similarity']-a['control']<.23:return False
    return any(r['id']in frames and r['held']and r['agree']>=20 and r['rate']>=.17 for r in a['views'])

def corroborate(scene,sw,pose,probes,wide):
    from Field.sa_client import consensus
    good=[r for r in probes if r['stable']]
    check=consensus(good,heldout=True,required=2,diameter=.07)
    if not check or (wide and len(check['frames'])<4):return
    stats=evidence(scene,sw,pose)
    pose['structures']=stats
    if not trusted(stats,check['frames']):return
    check.update(verification='objects and bearings',instances=stats['instances'],families=stats['families'],points=stats['count'])
    return check
