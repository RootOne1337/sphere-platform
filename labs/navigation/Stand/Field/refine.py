"""Cross-view geometric verification against the independent, textured triangle map."""
from Field.rings import *
from map_view import new_scene,sc
from refresh import normalize
from scipy.spatial import cKDTree
from dataclasses import asdict

def gray(im):
    return cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)if im.ndim==3 else im

def unit(x):
    return x/np.linalg.norm(x,axis=1,keepdims=True).clip(1.e-9)

def measure(reference,query,depth,rays,heading,pitch,width,focal,view):
    # Mask flat texture, silhouette edges and mixed-depth pixels before optical flow.
    a=normalize(cv2.GaussianBlur(reference,(3,3),.65));b=normalize(query)
    ok=(depth>1.3)&(depth<126)
    dt=cv2.dilate(depth,None)-cv2.erode(depth,None)
    good=ok&(dt<depth*.18)
    good[:6]=False;good[-6:]=False
    src=cv2.goodFeaturesToTrack(a,650,.003,4,mask=good.astype('u1')*255,blockSize=5)
    if src is None or len(src)<15:return
    src=src[:,0]
    params=dict(winSize=(17,17),maxLevel=2,criteria=(3,24,.015))
    dst,valid,e=cv2.calcOpticalFlowPyrLK(a,b,src,None,**params)
    back,validback,_=cv2.calcOpticalFlowPyrLK(b,a,dst,None,**params)
    keep=(valid[:,0]>0)&(validback[:,0]>0)&(np.linalg.norm(src-back,axis=1)<.85)
    keep&=(e[:,0]<42)&(np.linalg.norm(dst-src,axis=1)<.18*width)
    keep&=(dst[:,0]>4)&(dst[:,0]<width-5)&(dst[:,1]>4)&(dst[:,1]<a.shape[0]-5)
    if keep.sum()<7:return
    x,y=src[keep].astype(int).T
    # The ray-caster samples at x-width/2. Sensor pixel centres use (width-1)/2.
    pixel=dst[keep].astype(float)
    ref=rays[y,x].astype(float)*depth[y,x,None]
    return rays_from_matches(ref,pixel,heading,pitch,width,a.shape[0],focal,view)

def rays_from_matches(ref,pixel,heading,pitch,width,height,focal,view):
    az=np.full(len(pixel),heading)
    right=np.stack((np.sin(az),-np.cos(az),np.zeros(len(pixel))),1)
    f=np.stack((np.cos(az)*math.cos(pitch),np.sin(az)*math.cos(pitch),np.full(len(pixel),math.sin(pitch))),1)
    down=np.cross(f,right)
    d=unit(f+right*((pixel[:,0:1]-.5*(width-1))/focal)+down*((pixel[:,1:2]-.5*(height-1))/focal))
    return ref,d,right,np.full(len(pixel),view)

def fit(parts,nearest=2.2,rot_limit=.17,robust=False):
    # Solve one shared camera centre and two angles for the entire sweep, in tangent planes.
    if not parts:return None
    P,D,R,views=[np.concatenate(rows)for rows in zip(*parts)]
    if len(P)<28:return None
    distance=np.linalg.norm(P,axis=1)
    tangent=unit(np.cross([0.,0.,1.],D))
    basis=np.stack((tangent,np.cross(tangent,D)),axis=1)
    A=np.empty((len(P),2,5))
    A[:,:,:3]=basis/distance[:,None,None]
    A[:,:,3]=np.einsum('ijk,ik->ij',basis,np.cross([0.,0.,1.],D))
    A[:,:,4]=np.einsum('ijk,ik->ij',basis,np.cross(R,D))
    b=np.einsum('ijk,ik->ij',basis,P)/distance[:,None]
    W=np.ones(len(P))
    thresholds=(.064,.032,.018,.012,.008,.006)
    if robust:
        W=robust_seed(A,b)
        thresholds=(.02,.012,.009,.006,.0045)
    for thresh in thresholds:
        w=W.repeat(2)**.5
        a=A.reshape(-1,5)*w[:,None];y=b.reshape(-1)*w
        prior=[.00001,.00001,.0003,.0001,.02] if robust else [.01,.01,.3,.04,1.0]
        lhs=a.T@a+np.diag(prior)
        x=np.linalg.solve(lhs,a.T@y)
        err=np.linalg.norm(np.einsum('ijk,k->ij',A,x)-b,axis=1)
        W=(1+(err/thresh)**2)**-1.6
    use=err<.0085
    k=int(use.sum())
    if k<10:return None
    ids,nums=np.unique(views[use],return_counts=True)
    viewCount=sum(int(v>=8)for v in nums)
    sectors=np.unique(np.floor(np.arctan2(D[use,1],D[use,0])*6/math.pi))
    residual=scale(np.median(err[use])*201)
    support=np.linalg.eigvalsh(A[use,:,:3].reshape(-1,3).T@A[use,:,:3].reshape(-1,3))
    spread=scale(support[0])
    report=dict(pairs=len(P),inliers=k,ratio=scale(k/len(P)),sectors=len(sectors),views=viewCount,
              residual=residual,spread=spread,shift=[scale(v)for v in x])
    okay=k>=42 and k/len(P)>.24 and len(sectors)>=4 and spread>.03 and np.linalg.norm(x[:3])<=nearest and abs(x[2])<.52 and abs(x[3])<rot_limit and abs(x[4])<.054
    return dict(**report,accepted=bool(okay))

def robust_seed(A,b):
    rng=np.random.default_rng(5157)
    n=len(A)
    # Test triplets from the whole sphere. Compare all hypotheses at the same angular scale.
    idx=rng.integers(0,n,(420,3))
    M=A[idx].reshape(-1,6,5);rhs=b[idx].reshape(-1,6,1)
    Mt=M.transpose(0,2,1)
    x=np.linalg.solve(Mt@M+np.diag([.000008,.000008,.0002,.00001,.001]),Mt@rhs)[:,:,0]
    keep=(np.linalg.norm(x[:,:3],axis=1)<6)&(abs(x[:,2])<.9)&(abs(x[:,3])<.25)&(abs(x[:,4])<.09)
    x=np.vstack((np.zeros(5),x[keep]))
    e=((A.reshape(-1,5)@x.T).reshape(n,2,-1)-b[:,:,None])
    e2=np.einsum('ijk,ijk->ik',e,e)
    weights=(1+e2/.012**2)**-1
    j=np.argmax(weights.sum(axis=0))
    return weights[:,j]**1.5

def geometric(scene,eye,heading,pitch,images,angles,*,width=400,n=4):
    height=width*9//16;f=F*width/640
    parts=[]
    for j in np.floor(np.arange(min(n,len(images)))*len(images)/min(n,len(images))).astype(int):
        im=gray(images[j])
        if im.shape!=(height,width):im=cv2.resize(im,(width,height),interpolation=cv2.INTER_AREA)
        h=heading+angles[j]
        rgb,depth,rays=scene.view(np.array(eye),h,pitch,w=width,h=height,focal=f)
        ref=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
        match=measure(ref,im,depth,rays,h,pitch,width,f,j)
        if match is not None:parts.append(match)
    return fit(parts)

def refine(scene,hit,images,angles,pitch,maxiter=2):
    origin=np.array(hit.eye);eye=origin.copy();heading=hit.heading;start=time.perf_counter()
    reports=[]
    for step in range(maxiter):
        r=geometric(scene,eye,heading,pitch,images,angles,width=400 if step==0 else 512)
        reports.append(r)
        if not r:break
        x,y,z,yaw,tilt=r['shift']
        if math.hypot(x,y)>2.35 or abs(z)>.55 or abs(yaw)>.2 or abs(tilt)>.09:break
        if not r['accepted']and (r['inliers']<23 or r['ratio']<.18):break
        eye+=[x,y,z];heading=angle(heading+yaw);pitch+=tilt
    ok=bool(reports[-1]and reports[-1]['accepted']and reports[-1]['views']>=2 and len(reports)>=2 and
            np.linalg.norm(eye-origin)<2.5 and np.linalg.norm(reports[-1]['shift'][:3])<.33)
    return dict(eye=eye.tolist(),heading=heading,pitch=pitch,accepted=ok,checks=reports,seconds=scale(time.perf_counter()-start))

def run(root,tag,filter_ids,limit=1):
    qs={q['id']:q for q in read(root/'queries.json')}
    trial=read(RUNS/(tag+'.json'))
    out=[]
    for pred in trial['queries']:
        name=pred['id']
        if filter_ids and name not in filter_ids:continue
        views=read_frames([root/p['path']for p in qs[name]['frames']])
        attempts=[]
        out.append(dict(id=name,attempts=attempts))
        if not pred['hits']:continue
        frames,az,pitch=covered_views(views)
        for selection in pred['hits'][:limit]:
            hit=Hit(**selection)
            start=time.perf_counter();scene=new_scene(hit.eye)
            init=scale(time.perf_counter()-start)
            result=refine(scene,hit,frames,az,pitch);del scene
            attempts.append(dict(hit=selection,init=init,**result))
            print(name,'accept',result['accepted'],'init',init,'solve',result['seconds'],[(r['inliers'],r['ratio'],r['views'],r['spread'],r['shift'][:3]) if r else None for r in result['checks']],flush=True)
        write(RUNS/(tag+'-verify.json'),out)
    truth={r['id']:r for r in read(root/'truth.json')['cases']}
    for row in out:
        gt=truth[row['id']]
        for q in row['attempts']:
            print(row['id'],q['accepted'],scale(math.dist(gt['eye'],q['hit']['eye'])),scale(math.dist(gt['eye'],q['eye'])),scale(math.degrees(angle(gt['yaw']-q['heading']))))
if __name__=='__main__':run(WORLD,'q4-classic',sys.argv[1:])
