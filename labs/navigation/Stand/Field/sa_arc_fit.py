"""Calibrate handheld archive arcs in bearing space. Analytic yaw, pitch and log-focal derivatives."""
from Field import *
from concurrent.futures import ThreadPoolExecutor
import cv2

def points(frame):
    g=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
    g=cv2.createCLAHE(clipLimit=1.75,tileGridSize=(7,5)).apply(g)
    kp,desc=cv2.ORB_create(1150,scaleFactor=1.17,nlevels=7,edgeThreshold=18,fastThreshold=9).detectAndCompute(g,None)
    if desc is None or len(kp)<24:raise ValueError('Textureless view')
    return np.array([k.pt for k in kp]),desc

def rays(p,a,b,lf):
    focal=204.*np.exp(lf)
    x=(p[:,0]-319.6)/focal;y=(p[:,1]-170.5)/focal
    t=1./np.sqrt(1.+x*x+y*y)
    c=np.cos(a);s=np.sin(a);u=np.cos(b);v=np.sin(b)
    flat=(u+y*v)*t
    q=np.c_[flat*c+x*s*t,flat*s-x*c*t,(v-y*u)*t]
    da=np.c_[-q[:,1],q[:,0],np.zeros(len(q))]
    db=np.c_[-c*q[:,2],-s*q[:,2],flat]
    df=np.c_[c*u,s*u,v]*t[:,None]-q*(t*t)[:,None]
    return q,da,db,df

def observations(images,coarse):
    n=len(images)
    with ThreadPoolExecutor(max_workers=3)as workers:
        data=list(workers.map(points,images))
        def pair(arg):
            i,j=arg
            a,da=data[i];b,db=data[j]
            pairs=cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da,db,k=2)
            match=[m for m,z in pairs if m.distance<.81*z.distance and m.distance<68.]
            if len(match)<7:return []
            sel={}
            for m in sorted(match,key=lambda p:p.distance):sel.setdefault(m.trainIdx,m.queryIdx)
            u=a[list(sel.values())];v=b[list(sel)]
            f=rays(u,coarse[i],-.16,0.)[0]-rays(v,coarse[j],-.16,0.)[0]
            moved=np.linalg.norm(u-v,axis=1)>max(2.4,47.*abs(angle(coarse[i]-coarse[j])))
            good=moved&(np.linalg.norm(f,axis=1)<.215)
            return [(i,j,p,q)for p,q in zip(u[good][:99],v[good][:99])]
        pairs=[(i,j)for i in range(n)for j in range(i+1,min(n,i+4))if .047<abs(angle(coarse[i]-coarse[j]))<1.17]
        matches=[row for seq in workers.map(pair,pairs)for row in seq]
    if len(matches)<86:raise ValueError('Insufficient feature pairs')
    return tuple(map(np.asarray,zip(*matches)))

def connect(i,j,use,n):
    counts=np.bincount((i*n+j)[use],minlength=n*n).reshape(n,n)
    linked=counts>=5
    reachable=np.eye(n,dtype=bool)|linked|linked.T
    for _ in range(math.ceil(math.log2(n))):reachable|=reachable@reachable
    if not reachable[0].all():raise ValueError('Disconnected bearing graph')
    return int(linked.sum())

def estimate(images,coarse):
    tic=time.perf_counter()
    n=len(images);i,j,p,q=observations(images,coarse)
    feature=scale(time.perf_counter()-tic)
    # First frame fixes the gauge. Adjacent rays constrain yaw and pitch simultaneously.
    a=coarse.copy();b=np.full(n,-.16);lf=0.;idx=np.arange(len(i))
    m=np.zeros((len(i),3,2*n+1))
    for scale_rad in (.066,.033,.016,.009,.006,.004,.003,.003):
        l,la,lb,lf0=rays(p,a[i],b[i],lf);r,ra,rb,rf0=rays(q,a[j],b[j],lf)
        diff=l-r
        weights=(1.+np.sum(diff*diff,1)/scale_rad**2)**-.67
        m[idx,:,i]=la;m[idx,:,j]=-ra
        m[idx,:,n+i]=lb;m[idx,:,n+j]=-rb
        m[:,:,-1]=lf0-rf0
        A=(m[:,:,1:]*weights[:,None,None]).reshape(-1,2*n)
        rhs=-(diff*weights[:,None]).ravel()
        prior=np.r_[np.full(n-1,.00009),np.full(n,.0006),.015]
        d=np.linalg.solve(A.T@A+np.diag(prior),A.T@rhs-prior*np.r_[a[1:]-coarse[1:],b+.16,lf])
        a[1:]+=np.clip(d[:n-1],-.18,.18)
        b+=np.clip(d[n-1:-1],-.16,.16)
        lf+=np.clip(d[-1],-.093,.093)
    f=204.*math.exp(lf)
    err=np.linalg.norm(rays(p,a[i],b[i],lf)[0]-rays(q,a[j],b[j],lf)[0],axis=1)
    use=err<.012
    edges=connect(i,j,use,n)
    if use.sum()<84 or np.median(err[use])>.009 or abs(b).max()>.65 or not 186.<f<226.:raise ValueError('Unreliable projection')
    gap=np.max(np.diff(np.r_[np.sort(a%math.tau),np.min(a%math.tau)+math.tau]))
    return a,b,f,dict(method='orb-angular',focal=scale(f),angles=np.degrees(a).round(4).tolist(),pitch=b.round(6).tolist(),
        matches=int(use.sum()),edges=edges,p50px=scale(np.median(err[use])*f),maxGapDeg=scale(math.degrees(gap)),features=feature)

def verify_jacobian():
    rng=np.random.default_rng(2160)
    pts=rng.random((64,2))*[640,360];p=[-.6,.174,.017];eps=1.e-6
    q,*jac=rays(pts,*p)
    for k in range(3):
        step=p.copy();step[k]+=eps
        delta=(rays(pts,*step)[0]-q)/eps
        np.testing.assert_allclose(delta,jac[k],atol=8.e-7,rtol=0.)
    print('derivatives ok')
if __name__=='__main__':verify_jacobian()
