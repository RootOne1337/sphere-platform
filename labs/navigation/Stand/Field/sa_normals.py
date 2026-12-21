"""Angular edge support on bearings withheld from both pose fits.

A template selects one high-contrast normal per tile. The same normal is sampled
in the real camera and six deliberately displaced controls. No alignment search
or coordinate update is done by this verifier.
"""
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import cv2,math
from Field import scale,angle
import time
from Field.sa_landmarks import unused


from Field.refine import rays_from_matches,fit,gray,normalize
from Field.sa_geometry import indices
from Field.sa_vision import expose
from Field.sa_places import trusted
def measure(reference,query,depth,rays,heading,pitch,width,focal,view):
    # Bound photometric error first, then require a subpixel round trip.
    # Mask mixed-depth pixels to keep matches on a single 3D surface.
    a=normalize(cv2.GaussianBlur(reference,(3,3),.65));b=normalize(query)
    ok=(depth>1.3)&(depth<126)
    dt=cv2.dilate(depth,None)-cv2.erode(depth,None)
    good=ok&(dt<depth*.18)
    good[:6]=False;good[-6:]=False
    src=cv2.goodFeaturesToTrack(a,920,.003,4,mask=good.astype('u1')*255,blockSize=5)
    if src is None or len(src)<15:return
    src=src[:,0]
    params=dict(winSize=(17,17),maxLevel=2,criteria=(3,24,.015))
    dst,valid,e=cv2.calcOpticalFlowPyrLK(a,b,src,None,**params)
    back,validback,_=cv2.calcOpticalFlowPyrLK(b,a,dst,None,**params)
    keep=(valid[:,0]>0)&(validback[:,0]>0)&(np.linalg.norm(src-back,axis=1)<.40)
    keep&=(e[:,0]<32)&(np.linalg.norm(dst-src,axis=1)<.18*width)
    keep&=(dst[:,0]>4)&(dst[:,0]<width-5)&(dst[:,1]>4)&(dst[:,1]<a.shape[0]-5)
    if keep.sum()<7:return
    x,y=src[keep].astype(int).T
    # The ray-caster samples at x-width/2. Sensor pixel centres use (width-1)/2.
    pixel=dst[keep].astype(float)
    ref=rays[y,x].astype(float)*depth[y,x,None]
    return rays_from_matches(ref,pixel,heading,pitch,width,a.shape[0],focal,view)


def detail(scene,sw,pose,w=832,phase=.5):
    frames,angles=sw.original
    height=w*9//16;f=sw.focal640*w/640
    ids=indices(sw,phase=phase)
    def single(j):
        az=pose['heading']+angles[j]
        b=expose(gray(cv2.resize(frames[j],(w,height),interpolation=cv2.INTER_AREA)))
        rgb,d,rays=scene.view(np.asarray(pose['eye']),az,pose['pitch'],w=w,h=height,focal=f)
        return measure(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),b,d,rays,az,pose['pitch'],w,f,int(j))
    with ThreadPoolExecutor(max_workers=3)as workers:
        parts=[p for p in workers.map(single,ids)if p]
    return fit(parts,nearest=.20,robust=False)


def gradients(frame):
    lum=cv2.GaussianBlur(frame.astype('f'),(5,5),.98)
    gx=cv2.Sobel(lum,cv2.CV_32F,1,0,ksize=3,scale=1./8.)
    gy=cv2.Sobel(lum,cv2.CV_32F,0,1,ksize=3,scale=1./8.)
    return gx,gy,np.hypot(gx,gy)


def normals(scene,eye,az,pitch,focal,im,j,w):
    h=w*9//16
    rgb,dist,ray=scene.view(eye,az,pitch,w=w,h=h,focal=focal*w/640.)
    gx,gy,power=gradients(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY))
    power[(dist<2.8)|(dist>120.)|~np.isfinite(dist)]=0.
    # Compare each local gradient along the image normal, never its tangent.
    H,W=(h-32)//8,(w-32)//8
    block=power[16:16+H*8,16:16+W*8].reshape(H,8,W,8).transpose(0,2,1,3).reshape(H,W,64)
    peak=block.argmax(2).ravel()
    y,x=np.unravel_index(np.arange(len(peak)),(H,W))
    y=16+y*8+peak//8;x=16+x*8+peak%8
    keep=power[y,x]>5.
    if keep.sum()<24:return
    y,x=y[keep],x[keep]
    a=power[y,x]
    nx=gx[y,x]/a;ny=gy[y,x]/a
    vec=np.asarray([0,-6,6,-10,10,-14,14],'f')
    u=x[:,None]+np.rint(nx[:,None]*vec).astype('i')
    v=y[:,None]+np.rint(ny[:,None]*vec).astype('i')
    q=cv2.cvtColor(cv2.resize(im,(w,h),interpolation=cv2.INTER_AREA),cv2.COLOR_BGR2GRAY)
    dx,dy,n=gradients(q)
    magnitude=n[v,u]
    strength=magnitude/np.maximum(np.maximum(1.45,.42*magnitude[:,1:].max(1))[:,None],magnitude)
    cos=(nx[:,None]*dx[v,u]+ny[:,None]*dy[v,u])/np.maximum(magnitude,.15)
    score=strength*(2.*cos**2-1.)
    return ray[y,x]*dist[y,x,None],a,score,np.full(len(a),j),magnitude


def witness(scene,sw,pose,w=448):
    frames,angles=sw.original
    ids=unused(sw)
    if len(ids)<6:return {}
    if len(ids)>9:ids=[ids[k] for k in np.rint(np.linspace(0,len(ids)-1,9)).astype(int)]
    eye=np.array(pose['eye'])
    def one(j):
        return normals(scene,eye,pose['heading']+angles[j],pose['pitch'],sw.focal640,frames[j],j,w)
    with ThreadPoolExecutor(max_workers=3)as workers:
        output=[v for v in workers.map(one,ids)if v is not None]
    if not output:return {}
    q,a,score,j,magnitude=map(np.concatenate,zip(*output))
    ordered=np.argsort(-a,kind='stable')
    _,unique=np.unique(np.floor(q[ordered]/.36).astype('i'),axis=0,return_index=True)
    loc=ordered[unique]
    q,score,j,magnitude=q[loc],score[loc],j[loc],magnitude[loc]
    az=np.floor((np.arctan2(q[:,1],q[:,0])-pose['heading'])*12/math.pi).astype(int)%24
    d=np.linalg.norm(q,axis=1)
    strong=(score[:,0]>.74)&(magnitude[:,0]>1.20*magnitude[:,1:].max(1))
    def census(mask):
        i=np.count_nonzero(mask)
        if not i:return dict(n=0)
        good=mask&strong
        dist=np.bincount(az[good],minlength=24)
        stats=score[mask].mean(0)
        return dict(n=int(i),hits=int(good.sum()),rate=scale(good.sum()/i),cells=len(np.unique(np.floor(q[good]/2),axis=0)),
               views=len(np.unique(j[good])),sectors=int((dist>=3).sum()),gap=scale(stats[0]-max(stats[1:])),score=scale(stats[0]))
    return dict(all=census(d>0.),close=census(d<9.),mid=census((d>=9.)&(d<=28.)),far=census(d>28.),
                raised=census((d>5.)&(q[:,2]>-.90)),upper=census((d>8.)&(q[:,2]>.5)))


def agrees(g):
    if not g:return False
    def support(k,hits,cells,sectors,gap):
        a=g.get(k)or{}
        return (a.get('hits',0)>=hits and a['cells']>=cells and a['sectors']>=sectors
                and a['views']>=5 and a['gap']>=gap)
    return (support('all',240,115,18,.13) and g['all']['rate']>=.08 and g['all']['views']>=7
            and support('mid',60,35,8,.10) and support('raised',75,55,8,.07))


def stable(pose):
    if not pose.get('accepted') or len(pose['checks'])<4:return False
    z=pose['checks'][-1]
    return bool(z and z['accepted']and z['ratio']>=.72 and z['views']>=5 and z['sectors']>=8
                and z['inliers']>=360 and z['residual']<=.49 and np.linalg.norm(z['shift'][:3])<.038)


def fit_again(scene,sw,start):
    current={k:start[k]for k in ('eye','heading','pitch')}
    checks=[]
    for w,ph in [(704,0.),(896,.5)]:
        check=detail(scene,sw,current,w,ph)
        if not check or not check['accepted']:return
        if check['views']<5 or check['sectors']<9 or check['inliers']<450 or check['spread']<.55:return
        if check['ratio']<.85 or check['residual']>.47:return
        if np.linalg.norm(check['shift'][:3])>.03 or abs(check['shift'][3])>.005:return
        checks.append(check)
        delta=check['shift']
        current['eye']=(np.array(current['eye'])+np.array(delta[:3])).tolist()
        current['heading']=angle(current['heading']+delta[3])
        current['pitch']+=delta[4]
    if not trusted(checks[-1]):return
    if math.dist(current['eye'],start['eye'])>.04:return
    return dict(current,checks=checks,accepted=True)


def leads(row):
    if row.get('rank')!=1 or row['count']<36:return False
    a,_,b,c=row['difference'][:4]
    return bool(np.isfinite([a,b,c]).all() and min(a,b,c)>=.035 and a>=.05)


def verify(scene,sw,out):
    """Refine a stable but weak first fit, never override an earlier twin veto."""
    if out.get('accept') or out.get('twins')or out.get('collision')or not stable(out['test']):return
    from Field.sa_separation import clear_body,competition
    from Field.sa_twins import challenge
    if not clear_body(out):return
    t=time.perf_counter()
    log={}
    out['normalCheck']=log
    try:
        # Use the same twelve bearings as the initial estimates. All new
        # edge evidence below comes from *other* camera cuts.
        pose=fit_again(scene,sw,out['test'])
        if not pose:return
        log['refined']=pose
        vote=witness(scene,sw,pose)
        log['support']=vote
        if not agrees(vote):return
        trial=dict(accept=True,test=pose,hold={},context={})
        if not clear_body(trial):return
        check=competition(scene,sw,pose)
        log['alternatives']=check
        if not leads(check):return
        challenge(scene,sw,trial)
        if 'twins'in trial:log['twins']=trial['twins']
        if not trial['accept']:return
        # A different winning location requires its own normal test.
        winner=trial['test']
        if winner is not pose or not trusted(winner['checks'][-1]):return
        out.update(test=pose,accept=True,distinct='subpixel tracks plus withheld gradient normals',
                   initialFit=out['test'],translations=check)
        if 'twins'in trial:out['twins']=trial['twins']
        log.pop('refined')
    finally:log['seconds']=scale(time.perf_counter()-t)
