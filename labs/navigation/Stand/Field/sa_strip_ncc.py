"""Close-range alignment against road texture outside the scooter, even on unlit surfaces."""
from Field.sa_bike import TILT,bearing,angle,gray,cv2,math,np
from numba import njit
from functools import lru_cache

def stretch(g):
    r=g.astype('f')
    lo=cv2.GaussianBlur(r,(0,0),3.)
    dev=(cv2.GaussianBlur(r*r,(0,0),3.)-lo*lo).clip(min=0)
    return ((r-lo)/np.sqrt(dev+(.41+lo*.021)**2)).clip(-2.2,2.2)
def part(scene,im,p,h,w=384,field=114.61):
    height=w*9//16;f=w*.5/math.tan(math.radians(field*.5))
    rgb,dep,rays=scene.view(p,h,TILT,w=w,h=height,focal=f)
    u=gray(cv2.resize(im,(w,height),interpolation=cv2.INTER_AREA))
    a=stretch(cv2.GaussianBlur(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),(3,3),.65))
    b=stretch(u)
    y,x=np.ogrid[:height,:w]
    xx=abs(x/w-.5);yy=y/height
    ok=(dep>1.3)&(dep<16.)&(xx<.47)&(yy<.935)&(yy>.47)&(xx>.26)
    ok&=(abs(a)>.28)
    y,x=np.nonzero(ok)
    d=rays[y,x].astype('f')*dep[y,x,None]
    r=a[y,x]
    right=np.array([math.sin(h),-math.cos(h),0.],dtype='f')
    basis=np.stack((right,bearing(h),[0.,0.,1.])).astype('f')
    pts=np.column_stack([d@basis.T,r]).astype('f')
    return b,pts,f

@njit(cache=True)
def score(b,pts,f,delta):
    out=np.empty(len(delta),np.float32)
    co=math.cos(TILT);si=math.sin(TILT)
    cx=.5*(b.shape[1]-1);cy=.5*(b.shape[0]-1)
    for k in range(len(delta)):
        dx,dy,dz,h=delta[k,0],delta[k,1],delta[k,2],delta[k,3]
        c=math.cos(h);s=math.sin(h)
        ab=aa=bb=0.
        for j in range(len(pts)):
            x=pts[j,0]-dx;y=pts[j,1]-dy;z=pts[j,2]-dz
            fw=c*y-s*x
            depth=co*fw+si*z
            if depth<.2:continue
            u=cx+f*(c*x+s*y)/depth
            v=cy+f*(si*fw-co*z)/depth
            if not (0<u<b.shape[1]-1 and 0<v<b.shape[0]-1):continue
            i=int(u);m=int(v);q=u-i;r=v-m
            hit=(1-r)*((1-q)*b[m,i]+q*b[m,i+1])+r*((1-q)*b[m+1,i]+q*b[m+1,i+1])
            val=pts[j,3]
            aa+=val*val
            bb+=hit*hit
            ab+=hit*val
        out[k]=ab/math.sqrt(max(aa*bb,1.e-6))
    return out

@lru_cache(maxsize=24)
def grid(shape,step):
    return np.array(np.meshgrid(*[np.arange(-n,n+1)*s for n,s in zip(shape,step)]),dtype='f').reshape(4,-1).T.copy()

def peak(b,pts,f):
    if len(pts)<2000:return
    g=grid((3,6,3,2),(.035,.10,.03,.008))
    sel=pts[::max(1,len(pts)//230)].copy()
    a=score(b,sel,f,g)
    idx=np.argpartition(a,-6)[-6:]
    d=(g[idx,None,:]+grid((1,2,1,1),(.018,.047,.015,.0045))).reshape(-1,4)
    t=pts[::max(1,len(pts)//580)].copy()
    rank=score(b,t,f,d)
    best=d[rank.argmax()]
    for m in (1.,.46):
        dd=best+grid((1,1,1,1),(.012,.036,.012,.0038))*m
        r=score(b,t,f,dd)
        best=dd[r.argmax()]
    return best,float(score(b,pts,f,best[None,:])[0]),float(a.max())

def preload():
    score(np.ones((4,4),'f'),np.ones((2,4),'f'),55.,np.zeros((1,4),'f'))

def dark(im):
    a=im[im.shape[0]*2//3::8,::8]
    return cv2.mean(a)[1]<36.

def grade_seed(scene,previous,proposal,slope):
    # Intersect the actual map beneath the two visual estimates. Preserve the
    # observed seat height. Ignore kerbs, gaps and vertically stacked road decks.
    points=np.linspace(previous,proposal,5).astype('f')
    step=np.linalg.norm(proposal[:2]-previous[:2])
    if step<.03:return proposal
    _,depth=scene.sample(points,np.tile(np.array([0.,0.,-1.],'f'),(5,1)))
    if min(depth)<1.17 or max(depth)>2.24:return
    ground=points[:,2]-depth
    dz=ground[-1]-ground[0]
    if abs(dz)>step*.30+.022 or abs(dz-step*slope)>.085+step*.095:return
    if abs(ground-np.linspace(ground[0],ground[-1],5)).max()>.035:return
    return proposal+np.array([0.,0.,dz])

def coast(speed,tick,keys,slope,before=None):
    if speed<2.8 or 's'in keys or 'Space'in keys:return speed
    if 'w'in keys:
        # Observed loading transition on a steep ascent. Do not remove the
        # initial acceleration from rest, or alter the level road model.
        if slope<=.06 or before is None or before<=4.05:return speed
        weight=min(1.,(slope-.06)/.055)*min(1.,(before-4.05)/.75)
        uphill=before+tick*max(-.70,3.8-18.*slope)
        return speed+weight*(uphill-speed)
    if slope>-.06:return speed
    return min(18.,speed+tick*min(3.6,max(0.,-18.*slope-.75)))

def feasible(shift,corr):
    # A distant correction supported by a weak secondary period of the road
    # must not overturn the short, time-bounded motion prediction.
    return abs(shift[1])<=.29 or corr>=.55

def constrained(b,samples,f,grade):
    # Evaluate a second set of candidates close to the local tangent plane.
    # Use these only after the unconstrained optimum failed quality controls.
    grid0=grid((3,5,1,2),(.034,.064,.022,.008)).copy()
    grid0[:,2]+=grid0[:,1]*grade
    small=samples[::max(1,len(samples)//330)].copy()
    scores=score(b,small,f,grid0)
    best=grid0[np.argpartition(scores,-5)[-5:]]
    for m in (1.,.47):
        steps=grid((1,1,1,1),(.016,.033,.011,.0039))*m
        steps[:,2]+=steps[:,1]*grade
        fine=(best[:,None,:]+steps).reshape(-1,4)
        hits=score(b,small,f,fine)
        best=fine[hits.argmax()][None,:]
    return best[0],float(score(b,samples,f,best)[0])

def estimate(scene,frame,p,h,field,*,grade=None):
    b,samples,f=part(scene,frame,p,h,field=field)
    if len(samples)<3400:return
    valid=np.arange(len(samples))%3==0
    answer=peak(b,samples[~valid],f)
    return confirm(b,samples,f,p,h,answer,valid,grade)


def confirm(b,samples,f,p,h,answer,valid,grade):
    if not answer:return
    v,corr,coarse=answer
    alternative=False
    if grade is not None and (not feasible(v,corr) or (.16<corr<.40 and abs(grade)>.075)):
        v,corr=constrained(b,samples[~valid],f,grade)
        alternative=True
        if not feasible(v,corr):return
    if corr<.40:return
    tests=np.array([[0,0,0,0],[0,.32,0,0],[0,-.32,0,0],[.12,0,0,0],[-.12,0,0,0],[0,0,0,.034],[0,0,0,-.034]],'f')+v
    checks=[]
    for sign in (-1,1):
        trial=samples[valid&(sign*samples[:,0]>0.)]
        if len(trial)<360:return
        checks.append(score(b,trial,f,tests))
    y=np.array(checks)
    gap=y[:,0]-y[:,1:].max(1)
    if min(y[:,0])<.255 or min(gap)<.029 or gap.mean()<.065:return
    delta=bearing(h-math.pi/2)*v[0]+bearing(h)*v[1]+np.array([0.,0.,v[2]])
    report=dict(inliers=0,ratio=0.,strip=dict(correlation=round(corr,4),support=[round(float(g),4)for g in y[:,0]],
        margin=[round(float(g),4)for g in gap],shift=[round(float(g),5)for g in v]))
    if alternative:report['strip']['constrained']=True
    return p+delta,angle(h+v[3]),TILT,report
