"""Camera-to-camera validation. Only measurements share a projection. No retouching of saved frames."""
from Field.sa_cross import *
from Field.stereo import partial_scene
from Field.refine import normalize
from Field.sa_vision import expose
from functools import lru_cache

def axes(h,p):
    c=math.cos(h);s=math.sin(h);a=math.cos(p);b=math.sin(p)
    return np.array([[c*a,s*a,b],[s,-c,0.],[c*b,s*b,-a]])

@lru_cache(maxsize=6)
def angular(view):
    ref=reference(view)
    raw=original(ref)
    v,u=np.indices((360,640),dtype=np.float32)
    rays=np.stack([np.ones_like(v),(u-319.6)/204.5,(v-170.5)/204.5],axis=2)@axes(ref['az'],ref['pitch'])
    rays/=np.linalg.norm(rays,axis=2,keepdims=True)
    s=partial_scene(ref['eye'])
    start=np.broadcast_to(ref['eye'],rays.reshape(-1,3).shape)
    _,depth=s.sample(start,rays.reshape(-1,3))
    return raw,rays,depth.reshape(v.shape)

def align(meta):
    ref=meta['reference'];view=meta['view']
    if ref!=reference(view):raise ValueError('Different source')
    path=NATIVE/(meta['tag']+'.png')
    if digest(path)!=meta['sha256']:raise ValueError('Different render')
    frame=cv2.imread(str(path))
    img,rays,depth=angular(view)
    off=np.array(ref['eye'])-meta['eye']
    vectors=rays+off[None,None,:]/np.where((depth>1)&(depth<190),depth,1000.)[:,:,None]
    local=vectors@axes(meta['az'],meta['pitch']).T
    h,w=frame.shape[:2];field=OPTICS[ref['lens']][0]
    f=(w*.5)/math.tan(math.radians(field/2.))
    u=f*local[:,:,1]/local[:,:,0]+(w-1)*.5
    v=f*local[:,:,2]/local[:,:,0]+(h-1)*.5
    warped=cv2.remap(frame,u.astype('f'),v.astype('f'),cv2.INTER_LINEAR)
    valid=(local[:,:,0]>.1)&(u>3)&(u<w-4)&(v>3)&(v<h-4)
    valid[:14]=False;valid[325:]=False;valid[:,:16]=False;valid[:,624:]=False
    return img,warped,valid,depth

def stats_pair(src,out,valid):
    y,z=[cv2.cvtColor(a,cv2.COLOR_BGR2GRAY)for a in (src,out)]
    def describe(q):
        return dict(median=scale(np.median(q)),mean=scale(np.mean(q)),p10=scale(np.quantile(q,.1)),p90=scale(np.quantile(q,.9)),
            crushed=scale((q<=15).mean()),clipped=scale((q>=244).mean()))
    def rgb(a):return [scale(m)for m in a[valid].mean(0)[::-1]]
    def delta(a,b):
        d=(a[valid].astype(float)-b[valid])
        return scale(np.abs(d).mean())
    a=normalize(expose(y));b=normalize(expose(z))
    mask=cv2.erode(valid.astype('u1'),np.ones((9,9),'u1'))
    key=cv2.goodFeaturesToTrack(a,1100,.005,6,mask=mask*255)
    agreement=None
    if key is not None:
        flow=dict(winSize=(19,19),maxLevel=1,criteria=(3,24,.015))
        loc,m1,e=cv2.calcOpticalFlowPyrLK(a,b,key,None,**flow)
        check,m2,_=cv2.calcOpticalFlowPyrLK(b,a,loc,None,**flow)
        good=(m1.ravel()==1)&(m2.ravel()==1)
        good&=(np.linalg.norm((key-check).reshape(-1,2),axis=1)<.9)&(e.ravel()<45)
        d=np.linalg.norm((key-loc).reshape(-1,2),axis=1)
        keep=good&(d<3)
        agreement=dict(total=len(key),near=int(keep.sum()),fraction=scale(keep.mean()),
              error=stats(d[keep])if keep.any()else None)
    return dict(pixels=int(valid.sum()),android=describe(y[valid]),stand=describe(z[valid]),
        rgbClient=rgb(src),rgbStand=rgb(out),grayMAE=delta(y,z),rgbMAE=delta(src,out),localFlow=agreement)

def evaluate(tag):
    meta=read(NATIVE/f'{tag}.json')
    src,out,valid,depth=align(meta)
    result=stats_pair(src,out,valid)
    zones={}
    for k,j in [('near',(depth>1.3)&(depth<=20)),('far',(depth>20)&(depth<160)),('background',~((depth>1.3)&(depth<160)))]:
        if np.count_nonzero(valid&j)>500:zones[k]=stats_pair(src,out,valid&j)
    return dict(meta=meta,frame=result,zones=zones)

def batch(title,tags):
    rows=[]
    for tag in tags:
        if not re.fullmatch('[a-z0-9-]+',tag):raise ValueError(tag)
        r=evaluate(tag);rows.append(r)
        f=r['frame']
        print(tag,f['android']['mean'],f['stand']['mean'],f['grayMAE'],f['rgbMAE'],f['localFlow'],flush=True)
    save('sa-compare-'+title,dict(scope='Paired via camera estimates, same rays and finite map depth. Reference frame is Android. No server weather or lighting metadata. Absolute difference in 8-bit values includes seasonal assets, transient objects, geometry and postprocessing. Flow near counts bidirectionally checked corners within 3 px at 640x360. No claim of pose accuracy.',profiles=rows))
if __name__=='__main__':batch(sys.argv[1],sys.argv[2:])
