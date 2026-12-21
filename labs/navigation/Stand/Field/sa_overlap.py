"""Calibrate image bearings by matching horizontal shifts between overlapping cylinders.
Times only limit the search window. They cannot provide an edge or a position on their own.
"""
from Field import *
import cv2
from functools import lru_cache

S=416
HALF=242
@lru_cache(maxsize=9)
def remap(w,h,field,pitch,deep=False):
    resolution,half,bottom,top=(304,282,-.77,.225)if field>=110 else(S,HALF,-.295,.295)
    if deep:bottom,top=-.93,.208
    longitude=np.arange(-half,half+1,dtype='f')[None,:]/resolution
    altitude=np.linspace(bottom,top,120 if deep else 80,dtype='f')[:,None]
    x=np.cos(longitude);a=np.sin(longitude)
    sn=math.sin(pitch);cs=math.cos(pitch);z=altitude
    focal=.5*w/math.tan(math.radians(.5*field))
    depth=cs*x+sn*z
    u=(w-1)*.5+focal*a/depth
    v=(h-1)*.5+focal*(sn*x-cs*z)/depth
    return cv2.convertMaps(u.astype('f'),v.astype('f'),cv2.CV_16SC2)

def strip(im,field,pitch,deep=False):
    h,w=im.shape[:2]
    g=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)if im.ndim==3 else im
    # Match the most detailed axis at high resolution, pool vertically for speed.
    image=cv2.remap(g,*remap(w,h,field,pitch,deep),cv2.INTER_LINEAR).astype('f')
    a=cv2.GaussianBlur(image,(3,3),.9)
    b=a-(cv2.GaussianBlur(a,(0,0),5.2,2.1)if deep else cv2.GaussianBlur(a,(0,0),4.5,1.8))
    d=np.sqrt(cv2.GaussianBlur(b*b,(0,0),6.,2.8)+2.)
    return (b/d).reshape(60 if deep else 40,2,-1).mean(1)

def peak(a,b,expected,tol=.202,resolution=S):
    # For a clockwise camera turn a fixed object shifts left in angular image space.
    mid=round(angle(expected)*resolution);radius=round(tol*resolution)
    w=a.shape[1];lo=max(0,radius-mid);hi=min(w,w-radius-mid)
    if hi-lo<65:return
    q=a[:,lo:hi];window=b[:,lo+mid-radius:hi+mid+radius]
    if np.mean(q*q)<.014:return
    def scores(x,y):return cv2.matchTemplate(y,x,cv2.TM_CCOEFF_NORMED)[0]
    cost=scores(q,window)
    j=int(np.argmax(cost));top=cost[j]
    if j<2 or j>=len(cost)-2 or top<.52:return
    cost2=cost.copy();cost2[j-6 if j>=6 else 0:j+7]=-1.
    if top-cost2.max()<.09:return
    # Demand independent agreement in two vertical bands with informative detail.
    votes=0
    for start in range(0,len(q),10):
        sub=q[start:start+10]
        if np.mean(sub*sub)<.012:continue
        row=scores(sub,window[start:start+10])
        if abs(row.argmax()-j)<=2 and row.max()>.48:votes+=1
    if votes<2:return
    slope=.5*(cost[j+1]-cost[j-1])
    delta=float(np.clip(slope/max(1e-6,2*top-cost[j+1]-cost[j-1]),-.5,.5))
    diff=expected+(mid+j-radius+delta)/resolution-angle(expected)
    return diff,float(top*top*votes)

def bearings(images,times,field=70.,pitch=math.atan2(-.144,7.)):
    try:return _bearings(images,times,field,pitch)
    except ValueError as ex:
        if field<110 or not str(ex).startswith(('Weak overlap','Unstable angular overlaps')):raise
        # The character can still be stationary for the first two packets. Promote
        # more distant, overlapping bearings only when they pass the same image tests.
        try:ids,angles,report=_bearings(images,times,field,pitch,extended=True)
        except ValueError:
            ids,angles,report=_bearings(images,times,field,pitch,extended=True,deep=True)
        report.update(method='wide cylinder overlap',initialFailure=str(ex))
        return ids,angles,report

def _bearings(images,times,field,pitch,extended=False,deep=False):
    tic=time.perf_counter()
    if len(images)!=len(times) or not 8<=len(images)<=48 or not np.isfinite(times).all() or np.any(np.diff(times)<=0):
        raise ValueError('Bad timestamps')
    n=len(images)
    if not 65<=field<=130 or abs(pitch)>.5:raise ValueError('Unverified optics')
    views=[strip(f,field,pitch,deep)for f in images]
    edges=[]
    for i in range(n):
        for j in range(i+1,n):
            expected=-(times[j]-times[i])*math.tau/3.55
            if abs(angle(expected))>(1.32 if extended else .78):continue
            p=peak(views[i],views[j],expected,.46 if extended and not i else .28,304)if field>=110 else peak(views[i],views[j],expected)
            if p:edges.append((i,j,*p))
    connected={0}
    for _ in images:
        for i,j,_,__ in edges:
            if i in connected or j in connected:connected.update((i,j))
    ids=np.array(sorted(connected))
    edges=[e for e in edges if e[0]in connected]
    if len(ids)<max(8,int(.75*n))or len(edges)<len(ids)+2:
        raise ValueError(f'Weak overlap {len(ids)}/{n} on {len(edges)} edges')
    i,j,b,w=map(np.array,zip(*edges));basis=np.eye(n)
    A=(basis[j]-basis[i])[:,ids[1:]]
    weight=w**.5
    for _ in range(4):
        sol=np.linalg.lstsq(A*weight[:,None],b*weight,rcond=None)[0]
        errors=np.abs(A@sol-b);weight=w**.5/(1+(errors/.003)**2)
    headings=np.r_[0.,sol]
    ordered=np.sort(headings%math.tau)
    gap=np.max(np.diff(np.r_[ordered,ordered[0]+math.tau]))
    # No interpolation over sky, no unverified heading, no unconnected input as frame zero.
    if gap>math.radians(47) and deep and field>=110 and len(ids)>=16 and len(edges)>=2*len(ids):
        # A long capture interval need not create an actual hole in the panorama.
        # Require full visibility in all retrieval bands and two-sided coverage
        # of every joint, with a tighter angular fit than on a normal sweep.
        if gap<math.radians(field*.67)and errors.max()<.004 and not np.any(np.diff(headings)>.012):
            from Field.rings import polar
            from Field.sa_axiscast import LAT
            focal=320./math.tan(math.radians(.5*field))
            _,visible=polar([images[k]for k in ids],headings,pitch,960,LAT,focal)
            if not np.all(visible):raise ValueError('Unmeasured part of wide panorama')
        else:raise ValueError('Unverified wide gap')
    elif gap>math.radians(47) or np.any(np.diff(headings)>.025)or np.percentile(errors,90)>.005 or errors.max()>.025:
        raise ValueError(f'Unstable angular overlaps {math.degrees(gap):.1f} {errors.max():.4f}')
    report=dict(method='cylinders',count=len(ids),edges=len(edges),bridged=0,lowerBand=deep,coverageGap=scale(math.degrees(gap)),
              residualDeg=stats(np.degrees(errors)),firstSource=int(ids[0]),measuredDegrees=np.degrees(headings).round(2).tolist(),
              seconds=scale(time.perf_counter()-tic))
    return ids,headings,report
