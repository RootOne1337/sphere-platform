"""Visual control on a previously indexed course. Input here is always RGB or a key command.
The engine pose, wall clock of the engine and control-test logs have no place in this module.
"""
from Field import *
from Field.refine import gray,fit,measure
from map_view import new_scene
import cv2
cv2.setNumThreads(3)

def bearing(yaw):
    return np.array([math.cos(yaw),math.sin(yaw),0.])

def pedal_center(eye,heading):
    return eye-.21*bearing(heading)

def native_f(width):
    return .5*width/math.tan(math.radians(35))

def roots(d):
    x=d.astype(np.float32)
    return np.sqrt(x/np.maximum(x.sum(1,keepdims=True),1))

class CourseIndex:
    """Exact blocked RootSIFT search. No station range or initial pose."""
    def __init__(self,folder):
        meta=read(folder/'index.json')
        if meta['worldRevision']!=REV:raise ValueError('Different map')
        n=meta['count']
        for f in ('xyz.f32','sift.u8'):
            if digest(folder/f)!=meta['files'][f]:raise ValueError('Damaged course index')
        self.p=np.memmap(folder/'xyz.f32',dtype='<f4',mode='r',shape=(n,3))
        self.desc=np.memmap(folder/'sift.u8',dtype='u1',mode='r',shape=(n,128))
        self.origin=np.array(meta['origin'])
        self.sha=meta['routeSha256']

    def search(self,ds,chunk=24576):
        scores=np.full((len(ds),2),-1,dtype=np.float32)
        where=np.zeros((len(ds),2),np.int32)
        y=np.arange(len(ds))
        for a in range(0,len(self.desc),chunk):
            z=ds@roots(self.desc[a:a+chunk]).T
            j=z.argmax(1);right=z[y,j]
            replace=right>scores[:,0]
            where[replace,1]=where[replace,0];scores[replace,1]=scores[replace,0]
            where[replace,0]=j[replace]+a;scores[replace,0]=right[replace]
            z[y[replace],j[replace]]=-1
            j=z.argmax(1);replace=z[y,j]>scores[:,1]
            scores[replace,1]=z[y[replace],j[replace]];where[replace,1]=j[replace]+a
        good=(1-scores[:,0])<(1-scores[:,1])*.91**2
        # Reject ambiguous descriptors unless their 3D locations agree.
        good|=(np.linalg.norm(self.p[where[:,0]]-self.p[where[:,1]],axis=1)<.45)&(scores[:,0]>.92)
        return where[good,0],good

    def seed(self,bgr):
        start=time.perf_counter();w,h=448,252;f=native_f(w)
        g=gray(cv2.resize(bgr,(w,h),interpolation=cv2.INTER_AREA))
        if g.max()-g.min()<12:raise ValueError('Flat image')
        g=cv2.normalize(g,None,0,255,cv2.NORM_MINMAX)
        keys,d=cv2.SIFT_create(nfeatures=650,contrastThreshold=.022).detectAndCompute(g,None)
        if d is None or len(d)<40:raise ValueError('Too few features')
        ids,good=self.search(roots(d))
        if len(ids)<23:raise ValueError('No course evidence')
        p=self.p[ids];u=np.array([k.pt for k in keys])[good]
        K=np.array([[f,0,(w-1)/2],[0,f,(h-1)/2],[0,0,1.]])
        ok,R,t,j=cv2.solvePnPRansac(p,u,K,None,iterationsCount=3000,reprojectionError=2.2,confidence=.999,flags=cv2.SOLVEPNP_AP3P)
        if not ok or j is None or len(j)<21:raise ValueError('No converged PnP')
        j=j.ravel()
        if len(np.unique(np.round(p[j]*2),axis=0))<14:raise ValueError('Concentrated support')
        R,t=cv2.solvePnPRefineLM(p[j],u[j],K,None,R,t)
        R=cv2.Rodrigues(R)[0]
        xyz=self.origin-R.T@t.ravel()
        yaw=math.atan2(R[2,1],R[2,0]);pitch=math.asin(R[2,2])
        if abs(pitch)>.2 or abs(R[0,2])>.07:raise ValueError('Invalid upright solution')
        return xyz,yaw,pitch,dict(search=scale(time.perf_counter()-start),features=len(d),pairs=len(ids),inliers=len(j),landmarks=len(self.desc))

def expose(g):
    # The sensor in a dense night fog may span only ~20 gray levels, excluding lamps.
    # Lift detail above the fixed variance floor in normalize(), without changing stored footage.
    a=g[::4,::4]
    if cv2.mean(a)[0]>92:return g
    hist=np.bincount(a.ravel(),minlength=256).cumsum()
    low,high=np.searchsorted(hist,[a.size*.025,a.size*.975])
    dynamic=high-low
    if dynamic>108:
        # Bright sunset behind a nearly black road. Meter the lower third independently.
        foreground=a[len(a)*2//3:]
        level=int(np.searchsorted(np.bincount(foreground.ravel(),minlength=256).cumsum(),foreground.size*.78))
        if level<3 or level>48:return g
        knee=min(68,max(30,level+9))
        curve=np.interp(np.arange(256),[0,knee,255],[0,min(138.,4*knee),255])
        return cv2.LUT(g,curve.astype('u1'))
    if dynamic<9:return g
    gain=min(4.,118./dynamic)
    table=np.clip((np.arange(256)-low)*gain+26,0,255).astype('u1')
    return cv2.LUT(g,table)

def alignment(scene,image,eye,h,pitch,w=224,compensate=True,*,field=None):
    height=w*9//16;f=native_f(w) if field is None else w*.5/math.tan(math.radians(field*.5))
    rgb,dep,rays=scene.view(eye,h,pitch,w=w,h=height,focal=f)
    g=gray(cv2.resize(image,(w,height),interpolation=cv2.INTER_AREA))
    if compensate:g=expose(g)
    pair=measure(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),g,dep,rays,h,pitch,w,f,0)
    if pair is not None:return fit([pair],nearest=.85)

def valid(r,strict=False):
    if not r:return False
    if r['ratio']<(.73 if strict else .46)or r['inliers']<(58 if strict else 26)or r['residual']>(.55 if strict else .96):return False
    if r['sectors']<2 or r['spread']<.004:return False
    v=r['shift']
    return np.linalg.norm(v[:3])<(.24 if strict else .97)and abs(v[2])<.36 and abs(v[3])<(.055 if strict else .137)and abs(v[4])<.049

def cylinder(scene,image,eye,yaw,pitch,span=106):
    # Reproject the narrow camera to equal-angle columns. A yaw change translates this signal.
    # A lightweight correlation is only a proposal, verified downstream on multiple 3D surfaces.
    s=96;half=54
    col=np.arange(-half,half+1,dtype=np.float32)/s
    z=np.arange(-28,29,dtype=np.float32)[:,None]/s
    az=yaw-np.arange(-half-span,half+span+1,dtype=np.float32)/s
    ray=np.empty((len(z),len(az),3),dtype=np.float32)
    ray[:,:,0]=np.cos(az);ray[:,:,1]=np.sin(az);ray[:,:,2]=z
    ray/=np.linalg.norm(ray,axis=2,keepdims=True)
    colors,dep=scene.sample(np.broadcast_to(eye,(ray.shape[0]*ray.shape[1],3)),ray.reshape(-1,3))
    ref=cv2.cvtColor(colors.reshape(ray.shape),cv2.COLOR_RGB2GRAY)
    im=gray(image);h,w=im.shape
    cp,sp=math.cos(pitch),math.sin(pitch)
    x=np.cos(col);d=cp*x+sp*z
    fx=native_f(w)
    u=fx*np.sin(col)/d+(w-1)*.5
    v=fx*(sp*x-cp*z)/d+(h-1)*.5
    query=cv2.remap(im,u.astype('f'),v.astype('f'),cv2.INTER_LINEAR)
    def high(a):
        b=a.astype('f')
        return b-cv2.GaussianBlur(b,(0,0),2.3)*.84
    rr=high(ref);qq=high(query)
    vals=[]
    for lo,hi in ((0,len(z)),(0,27),(10,46),(26,57)):
        vals.append(cv2.matchTemplate(rr[lo:hi],qq[lo:hi],cv2.TM_CCOEFF_NORMED)[0])
    result=np.mean(vals,axis=0)
    picks=[]
    for _ in range(3):
        j=int(np.argmax(result))
        picks.append((angle(yaw+(span-j)/s),float(result[j])))
        result[max(0,j-5):j+6]=-5
    return picks

def sensor_gray(image):
    return expose(cv2.resize(gray(image),(320,180),interpolation=cv2.INTER_AREA))

def angular_motion(prev,curr):
    # Angular displacement measured from real images. It is only an initialization for the 3D solve.
    src=cv2.goodFeaturesToTrack(prev,145,.008,7,blockSize=5)
    if src is None or len(src)<15:return None
    opts=dict(winSize=(17,17),maxLevel=3,criteria=(3,16,.035))
    dst,v,e=cv2.calcOpticalFlowPyrLK(prev,curr,src,None,**opts)
    rev,b,_=cv2.calcOpticalFlowPyrLK(curr,prev,dst,None,**opts)
    ok=(v[:,0]>0)&(b[:,0]>0)&(e[:,0]<32)&(np.linalg.norm(rev-src,axis=2)[:,0]<.95)
    if ok.sum()<12:return None
    old,new=src[ok,0],dst[ok,0]
    dx=np.arctan((new[:,0]-159.5)/native_f(320))-np.arctan((old[:,0]-159.5)/native_f(320))
    mid=float(np.median(dx))
    if (np.abs(dx-mid)<.026).sum()<max(10,.46*len(dx)):return None
    return mid

class Vision:
    def __init__(self,scene,eye,yaw,pitch):
        self.scene=scene;self.eye=np.array(eye);self.yaw=yaw;self.pitch=pitch
        self.fails=0;self.total=0;self.last=None;self.prev=None
    @property
    def pos(self):return pedal_center(self.eye,self.yaw)
    @classmethod
    def start(cls,index,image):
        tic=time.perf_counter()
        xyz,yaw,pitch,data=index.seed(image)
        scene=new_scene(xyz)
        r=alignment(scene,image,xyz,yaw,pitch,320)
        if not valid(r,True):raise ValueError('No map confirmation '+str(r)[:200])
        v=np.array(r['shift'])
        result=cls(scene,xyz+v[:3],angle(yaw+v[3]),pitch+v[4])
        result.prev=sensor_gray(image)
        data.update(second=r,pose=[*result.eye,result.yaw,result.pitch],total=scale(time.perf_counter()-tic))
        return result,data

    def rescue(self,image):
        # Search nearby camera bearings on a cylinder. Intermediate fits may guide the next
        # iteration but are never sent to the controller until a second resolution agrees.
        tic=time.perf_counter();origin=self.pos.copy()
        for delta in (.40,0.,.95):
            start=origin+delta*bearing(self.yaw)
            picks=cylinder(self.scene,image,start+.21*bearing(self.yaw),self.yaw,self.pitch,span=163)
            for h,score in picks[:2]:
                if score<.075:continue
                q=self.pitch;eye=start+.21*bearing(h)
                for i in range(5):
                    item=alignment(self.scene,image,eye,h,q,320)
                    if not item or item['inliers']<20:break
                    v=np.array(item['shift'])
                    if np.linalg.norm(v[:3])>.99 or abs(v[2])>.37 or abs(v[3])>.12 or abs(v[4])>.052:break
                    eye+=v[:3];h=angle(h+v[3]);q+=v[4]
                    if xy(eye,origin)>2.0 or abs(q-self.pitch)>.05:break
                    if not valid(item,True)or np.linalg.norm(v[:3])>.09:continue
                    confirm=alignment(self.scene,image,eye,h,q,384)
                    if not valid(confirm,True) or confirm['ratio']<.79:continue
                    corr=np.array(confirm['shift'])
                    if np.linalg.norm(corr[:3])>.09 or abs(corr[3])>.012:continue
                    self.eye=eye+corr[:3];self.yaw=angle(h+corr[3]);self.pitch=q+corr[4]
                    self.prev=sensor_gray(image);self.fails=0
                    self.last=dict(accepted=True,points=confirm['inliers'],ratio=confirm['ratio'],
                                   duration=scale(time.perf_counter()-tic),wide=True,stepCheck=None,recovery=i+1)
                    return True
                if time.perf_counter()-tic>.58:return False
        return False

    def after_turn(self,image,step,sign=0):
        """Reacquire a standing camera after a short turn and bounded braking delay."""
        if not 0<=step<=2.1:return False
        tic=time.perf_counter();origin=self.pos.copy()
        order=(1,-1)if sign>=0 else(-1,1)
        # One pulse can add about four frames of rotation after the last good pose.
        angles=[0.]+[sign_*i*math.radians(4.)for i in range(1,10)for sign_ in order]
        for delta in angles:
            h=angle(self.yaw+delta);q=math.atan2(-.144,7.)
            eye=origin+(.21+step)*bearing(h)
            proposed=eye.copy();tests=[]
            for w in (256,320,384):
                r=alignment(self.scene,image,eye,h,q,w)
                if not r or r['inliers']<23 or r['sectors']<2 or r['ratio']<.35 or r['residual']>1.0:break
                d=np.asarray(r['shift'])
                if np.linalg.norm(d[:3])>.41 or abs(d[2])>.125 or abs(d[3])>.070 or abs(d[4])>.026:break
                eye+=d[:3];h=angle(h+d[3]);q+=d[4];tests.append(r)
            if len(tests)!=3:continue
            if any(not valid(a,True)or a['sectors']<3 or a['spread']<.02 for a in tests[-2:]):continue
            if np.linalg.norm(r['shift'][:3])>.065 or abs(r['shift'][3])>.012 or r['residual']>.4:continue
            if math.dist(eye,proposed)>.39 or abs(q+.0206)>.011:continue
            self.eye=eye;self.yaw=h;self.pitch=q;self.prev=sensor_gray(image);self.fails=0
            self.last=dict(accepted=True,points=r['inliers'],ratio=r['ratio'],duration=scale(time.perf_counter()-tic),
                           wide=True,recovery='turn',levels=len(tests),offset=scale(delta))
            return True
        return False

    def local_step(self,image,step):
        # A weak frame can recover position only within a bounded distance from the last fix.
        # Propose displacement from actual time under forward input. Never trust integrated speed alone.
        tic=time.perf_counter()
        if not 0.<=step<=2.1:return False
        for offset in (step,max(0.,step-.18),min(2.1,step+.20),max(0.,step-.42)):
            eye=self.eye+bearing(self.yaw)*offset
            prediction=eye.copy();h=self.yaw;q=self.pitch
            pairs=[]
            for w in (320,384,448):
                r=alignment(self.scene,image,eye,h,q,w)
                if not r or r['inliers']<19 or r['sectors']<2 or r['ratio']<.42 or r['residual']>1.17:break
                d=np.asarray(r['shift'])
                if np.linalg.norm(d[:3])>.25 or abs(d[2])>.085 or abs(d[3])>.038 or abs(d[4])>.024:break
                eye+=d[:3];h=angle(h+d[3]);q+=d[4];pairs.append(r)
            if len(pairs)==3:
                verified=[a for a in pairs if a['ratio']>=.64 and a['residual']<.58 and a['sectors']>=3
                            and a['spread']>.005 and np.linalg.norm(a['shift'][:3])<.135]
                if len(verified)<2 or pairs[-1]not in verified:continue
                if max(r['inliers']for r in verified)<25 or math.dist(eye,prediction)>.34:continue
                if abs(q+.0206)>.013 or abs(angle(h-self.yaw))>.049:continue
                self.eye=eye;self.yaw=h;self.pitch=q;self.prev=sensor_gray(image);self.fails=0
                self.last=dict(accepted=True,points=r['inliers'],ratio=r['ratio'],duration=scale(time.perf_counter()-tic),
                               wide=True,stepCheck=scale(offset),recovery='motion',levels=len(verified))
                return True
            if time.perf_counter()-tic>.28:break
        return False

    def update(self,image,step,turn=0.,check=False):
        tic=time.perf_counter()
        self.total+=1
        current=sensor_gray(image)
        measured=angular_motion(self.prev,current) if self.prev is not None else None
        if measured is not None and abs(measured)<.55:turn=measured
        p=self.pos+bearing(self.yaw+turn*.5)*step
        h=angle(self.yaw+turn)
        tilt=self.pitch
        best=None
        def try_angle(h,w=224,z=0.):
            eye=p+.21*bearing(h)
            eye[2]+=z
            r=alignment(self.scene,image,eye,h,tilt,w)
            if not valid(r):return None
            v=np.array(r['shift'])
            eye=eye+v[:3];h=angle(h+v[3]);q=tilt+v[4]
            if w>224 or check or abs(v[3])>.046 or np.linalg.norm(v[:3])>.40 or r['ratio']<.62 or self.fails:
                r=alignment(self.scene,image,eye,h,q,max(w,288))
                if not valid(r,True):return None
                v=np.array(r['shift']);eye+=v[:3];h=angle(h+v[3]);q+=v[4]
            return eye,h,q,r
        wide=False
        best=try_angle(h)
        curb=None
        if best is None and abs(turn)<.055:
            # One failed fit at a kerb: try a stronger geometric check one step up and down.
            for height in (0.,-.16):
                best=try_angle(h,320,height)
                if best:curb=height;break
        if best is None:
            wide=True
            picks=cylinder(self.scene,image,p+.21*bearing(h),h,tilt,span=149 if self.fails or turn else 82)
            for y,score in picks[:1]:
                best=try_angle(y)
                if best:break
        if best is not None:
            self.prev=current
            self.eye,self.yaw,self.pitch,r=best
            self.fails=0
        else:self.fails+=1;r=None
        self.last=dict(accepted=r is not None,points=r['inliers']if r else 0,ratio=r['ratio']if r else 0,
                       duration=scale(time.perf_counter()-tic),wide=wide,stepCheck=curb)
        return bool(r)
