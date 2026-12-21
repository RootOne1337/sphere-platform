"""Camera-only 360-degree input from the local offline engine. Relative angles come from pixels.
No engine log, start position, nearby station list or route is available to the matching functions.
"""
from Field.sa_pilot import Camera,Vision,CourseIndex,Observer,CLEAN,NATIVE,run,scenario,preset,SOURCE_GAME,native_f
from Field.sa_ground import Terrain as Ground
from Field import *
from Field.anchors import features,candidates,observe,F,gray
from concurrent.futures import ThreadPoolExecutor
from functools import cached_property
from Field.sa_overlap import bearings
import cv2
PITCH=math.atan2(-.144,7.)

class Bearings(np.ndarray):
    latitude=(PITCH-.342,PITCH+.342)

def photograph(page,camera):
    start=time.perf_counter()
    _,img=camera.get()
    times=[0.];frames=[img]
    page.keyboard.press('F7',delay=49)
    while time.perf_counter()-start<3.69:
        try:t,img=camera.get()
        except TimeoutError:
            # A stationary rotation may stall during first visibility of an area. Preserve the
            # actual gap. Never lengthen an active steering pulse or insert duplicate frames.
            if time.perf_counter()-start>3.64:break
            t,img=camera.get()
        if t-start>times[-1]+.045:
            times.append(t-start)
            frames.append(img)
        page.wait_for_timeout(12)
    take=np.unique(np.argmin(abs(np.asarray(times)[:,None]-np.linspace(0,3.55,22)[None,:]),axis=0))
    if len(take)<16:raise ValueError('Too few scan frames')
    return [frames[j]for j in take],np.array(times)[take],scale(time.perf_counter()-start)

def points(img):
    g=gray(cv2.resize(img,(512,288),interpolation=cv2.INTER_AREA))
    k,d=features(g)
    if d is None:return k,d
    return k[:400],d[:400]

def rays(px):
    x,y=((px-[255.5,143.5])/native_f(512)).T
    c,s=math.cos(PITCH),math.sin(PITCH)
    fwd=c+s*y
    return np.arctan2(x,fwd),np.arctan2(s-c*y,np.hypot(x,fwd))

def relative(frames,stamps):
    tic=time.perf_counter()
    if len(stamps)!=len(frames)or len(frames)<8 or not np.all(np.diff(stamps)>0):raise ValueError('Invalid look-around sequence')
    with ThreadPoolExecutor(max_workers=3)as workers:keys=list(workers.map(points,frames))
    n=len(frames);edges=[]
    for i in range(n):
        for j in range(i+1,n):
            expected=-(stamps[j]-stamps[i])*math.tau/3.55
            if abs(angle(expected))>1.015:continue
            pair=candidates(keys[i],keys[j])
            if pair is None:continue
            a,ap=rays(pair[0]);b,bp=rays(pair[1])
            delta=(b-a-expected+math.pi)%math.tau-math.pi
            delta=delta[(abs(ap-bp)<.012)&(abs(delta)<.29)]
            if len(delta)<6:continue
            mid=np.median(delta)
            use=delta[abs(delta-mid)<.011]
            if len(use)<6:continue
            edges.append((i,j,float(np.median(use)+expected),len(use)))
    if not edges:raise ValueError('No common bearings')
    seen={0}
    for _ in frames:
        for i,j,_,__ in edges:
            if i in seen or j in seen:seen.update((i,j))
    ids=np.array(sorted(seen))
    if len(ids)<8:raise ValueError('Disconnected sweep')
    basis=np.eye(n);A=[];b=[];w=[]
    for i,j,x,count in edges:
        if i not in seen:continue
        A.append(basis[j]-basis[i]);b.append(x);w.append(min(90,count))
    A=np.array(A)[:,ids[1:]]
    weights=np.sqrt(w)
    for _ in range(3):
        sol=np.linalg.lstsq(A*weights[:,None],np.array(b)*weights,rcond=None)[0]
        errors=np.abs(A@sol-b)
        weights=np.sqrt(w)/(1+(errors/.008)**2)
    headings=np.r_[0.,sol]
    ordered=np.sort(headings%math.tau)
    gap=np.max(np.diff(np.r_[ordered,ordered[0]+math.tau]))
    bridged=0
    missing=[]
    if math.radians(54)<gap<math.radians(125) and len(ids)>=15 and ids[-1]==n-1:
        # Blank sky and untextured walls give no points. Keep the two measured endpoints and
        # interpolate only intermediate exposure times. Flag them separately for verification.
        bridged=n-len(ids)
        missing=np.setdiff1d(np.arange(n),ids).tolist()
        headings=np.interp(stamps,stamps[ids],headings)
        ids=np.arange(n)
    if (gap>math.radians(54)and not bridged)or np.percentile(errors,80)>.014 or len(b)<len(ids):
        raise ValueError(f'Sweep underconstrained {len(ids)} frames, {len(b)} links, gap {math.degrees(gap):.1f}')
    report=dict(count=len(ids),bridged=bridged,interpolated=missing,edges=len(b),coverageGap=scale(math.degrees(gap)),seconds=scale(time.perf_counter()-tic),
          residualDeg=stats(np.degrees(errors)),firstSource=int(ids[0]),measuredDegrees=np.degrees(headings).round(2).tolist())
    return ids,headings,report

def stitch(images,angles,count=8):
    # Output camera model of the pre-existing atlas. Missing latitude bands stay masked.
    h,w=360,640
    y,x=np.mgrid[0:h,0:w].astype('f')
    x=(x-(w-1)*.5)/F;y=(y-(h-1)*.5)/F
    c,s=math.cos(PITCH),math.sin(PITCH)
    forward=c+s*y;up=s-c*y
    sh,sw=images[0].shape[:2];f=native_f(sw)
    aims=-np.arange(count)*math.tau/count
    frames=[]
    for aim in aims:
        nearest=np.zeros_like(x);u=np.zeros_like(x);v=u.copy();index=np.zeros_like(x,dtype='i2')
        for k,phi in enumerate(angles):
            d=angle(aim-phi)
            if abs(d)>1.65:continue
            centre=forward*math.cos(d)+x*math.sin(d)
            selected=centre>nearest
            if not selected.any():continue
            nearest[selected]=centre[selected]
            u[selected]=(x[selected]*math.cos(d)-forward[selected]*math.sin(d))
            index[selected]=k
        z=(nearest*c+up*s).clip(.01)
        u=(sw-1)*.5+f*u/z
        v=(sh-1)*.5+f*(nearest*s-up*c)/z
        canvas=np.zeros((h,w,3),'u1')
        for k in np.unique(index):
            rows,cols=np.where(index==k)
            a,b=cols.min(),cols.max()+1
            q=cv2.remap(images[k],u[:,a:b],v[:,a:b],cv2.INTER_LINEAR)
            mask=index[:,a:b]==k
            canvas[:,a:b][mask]=q[mask]
        frames.append(canvas)
    return frames,aims.view(Bearings)

class LiveSweep:
    """Only materialize sparse features if one of the refiners actually needs them."""
    def __init__(self,frames,az):
        self.images=frames;self.angles=az;self.pitch=PITCH;self.width=544
    @cached_property
    def features(self):
        from Field.anchors import reference_views
        return reference_views(self.images,self.angles,width=self.width)

def project(images,angles,count=8):
    # Every row of the perspective image is ordered by azimuth. Partition at angular bisectors.
    h,w=360,640
    x=(np.arange(w,dtype='f')[None,:]-(w-1)*.5)/F
    y=(np.arange(h,dtype='f')[:,None]-(h-1)*.5)/F
    c,s=math.cos(PITCH),math.sin(PITCH)
    forward=c+s*y;up=s-c*y
    sh,sw=images[0].shape[:2];f=native_f(sw)
    aims=-np.arange(count)*math.tau/count
    frames=[]
    for aim in aims:
        canvas=np.zeros((h,w,3),'u1')
        best=sorted((angle(aim-p),i)for i,p in enumerate(angles)if abs(angle(aim-p))<1.6)
        bounds=[np.zeros(h,'i')]
        for (a,_),(b,_)in zip(best,best[1:]):
            middle=float((a+b)*.5)
            if abs(middle)>1.30:bounds.append(np.full(h,0 if middle<0 else w,'i'))
            else:bounds.append(np.searchsorted(x[0],forward[:,0]*math.tan(middle)))
        bounds.append(np.full(h,w,'i'))
        for j,(d,k)in enumerate(best):
            start,end=bounds[j:j+2]
            left=int(start.min());right=int(end.max())
            if left>=right:continue
            local=x[:,left:right]
            nearest=forward*math.cos(d)+local*math.sin(d)
            z=(nearest*c+up*s).clip(.01)
            u=(sw-1)*.5+f*(local*math.cos(d)-forward*math.sin(d))/z
            v=(sh-1)*.5+f*(nearest*s-up*c)/z
            q=cv2.remap(images[k],u,v,cv2.INTER_LINEAR)
            cols=np.arange(left,right)
            mask=(start[:,None]<=cols)&(cols<end[:,None])
            np.copyto(canvas[:,left:right],q,where=mask[:,:,None])
        frames.append(canvas)
    return frames,aims.view(Bearings)

def prepare(images,times):
    tic=time.perf_counter()
    try:ids,headings,stats_=bearings(images,times)
    except ValueError as ex:
        ids,headings,stats_=relative(images,times)
        stats_.update(method='features',fallback=str(ex))
    stitched,angles=project([images[i]for i in ids],headings)
    sweep=LiveSweep(stitched,angles)
    sweep.original=([images[i]for i in ids],headings)
    stats_.update(prepared=scale(time.perf_counter()-tic))
    return sweep,stats_

def collect(name,route=None,hour=12,weather=1,ground=None):
    if not name.replace('-','').isalnum():raise ValueError(name)
    obs=Observer();o,_=preset()
    if route is not None or (hour,weather)!=(12,1):
        m,_=scenario('sweep',route or read(SOURCE_GAME/'sphere-route.json'),hour,weather)
        o.update(m)
    with run('range',overlay=o,observe=obs,bone=True,materials=ground)as page:
        page.keyboard.press('F8',delay=82)
        page.wait_for_timeout(685)
        cam=Camera(page)
        _,_=cam.get()
        origin=time.perf_counter()
        frames,times,elapsed=photograph(page,cam)
        page.wait_for_timeout(125)
    # Store only this short engineering capture and separate post-run evidence.
    dest=NATIVE/(name+'-ring.npz')
    np.savez(dest,times=times,**{f'v{j}':cv2.imencode('.jpg',im,[cv2.IMWRITE_JPEG_QUALITY,96])[1]for j,im in enumerate(frames)})
    write(NATIVE/(name+'-truth.json'),dict(seconds=elapsed,source=digest(dest),**obs.export(origin)))
    return frames,times,elapsed

def packet(name):
    with np.load(NATIVE/(name+'-ring.npz'),allow_pickle=False)as data:
        times=data['times']
        return [cv2.imdecode(data[f'v{j}'],cv2.IMREAD_COLOR)for j in range(len(times))],times

if __name__=='__main__':
    a,b,t=collect(sys.argv[1],ground=Ground())
    sweep,stats_=prepare(a,b)
    print(t,stats_,flush=True)
