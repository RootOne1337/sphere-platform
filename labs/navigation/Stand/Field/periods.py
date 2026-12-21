"""Disambiguate long roads by testing alternate translations of a repeating local ground pattern."""
from Field import *
from Field.stereo import partial_scene,agreement,refine,accepted_model
from Field.rings import Hit
import cv2

def shifts(scene,eye,span=22.,patch=3.5,step=.115):
    # Downward image of the map around the proposed pose only. No trajectory or place list.
    radius=int(np.ceil(span/step));half=int(np.ceil(patch/step))
    q=np.arange(-radius-half,radius+half+1,dtype='f')*step
    n=len(q)
    ray=np.array([0,0,-1],'f')
    origins=np.empty((n,n,3),'f')
    origins[:,:,0]=eye[0]+q[None,:]
    origins[:,:,1]=eye[1]+q[:,None]
    origins[:,:,2]=eye[2]+2.
    pix,d=scene.sample(origins.reshape(-1,3),np.broadcast_to(ray,(n*n,3)))
    z=d.reshape(n,n)
    grey=cv2.cvtColor(pix.reshape(n,n,3).astype('u1'),cv2.COLOR_RGB2GRAY).astype('f')
    mid=radius+half
    if not 2.5<z[mid,mid]<5.:return []
    # Combine contrast and lane-mark intensity. High pass avoids matches between blank walls.
    a=grey-.74*cv2.GaussianBlur(grey,(0,0),2.3)
    crop=a[radius:n-radius,radius:n-radius].copy()
    if crop.std()<1.25:return []
    response=cv2.matchTemplate(a,crop,cv2.TM_CCOEFF_NORMED)
    bound=np.arange(-radius,radius+1)
    dist=np.hypot(bound[:,None],bound[None,:])*step
    y,x=np.where((response==cv2.dilate(response,np.ones((23,23),'u1')))&(response>.32)&(dist>3.7)&(dist<=span))
    result=[]
    for j in np.argsort(-response[y,x]):
        a,b=y[j],x[j]
        dz=float(z[mid,mid]-z[a+half,b+half])
        if abs(dz)>1.70 or z[a+half,b+half]<.1:continue
        point=np.array(eye)+[(b-radius)*step,(a-radius)*step,dz]
        if all(xy(point,p)>2.4 for p,c in result):result.append((point,float(response[a,b])))
        if len(result)>=8:break
    return result

def reprobe(scene,sw,pose,alternatives,limit_s=1.55):
    start=time.perf_counter();trials=[]
    for point,power in alternatives:
        if time.perf_counter()-start>limit_s:break
        seed=Hit(0,point.tolist(),pose['heading'],power)
        test=refine(scene,seed,sw.images,sw.angles,pose['pitch'],maxiter=3)
        last=test['checks'][-1]
        area={}
        if test['accepted']and last and last['ratio']>.63:area=agreement(scene,test,sw)
        ok=bool(area and accepted_model(test,area)and last['ratio']>=.86 and last['residual']<=.4 and np.linalg.norm(last['shift'][:3])<.045)
        trials.append(dict(test=test,context=area,accept=ok,period=scale(power),kind='repeat'))
    return trials

def skyline(scene,sw,pose,options,az=896):
    """Sort translated candidates by the measured horizon, excluding the dominant nearby plane."""
    from Field.context import directions,masked_contrast,correlation
    from Field.rings import polar
    lat=np.linspace(.13,-.126,38,dtype='f')
    rays=directions(pose['heading']+np.arange(az)*math.tau/az,lat)
    query,visible=polar(sw.images,sw.angles,pose['pitch'],az,lat)
    ahead=[]
    for p,c in options:
        rgb,d=scene.sample(np.broadcast_to(p,(len(lat)*az,3)),rays.reshape(-1,3))
        depth=d.reshape(len(lat),az)
        mask=(depth>11.)&(depth<146.)&visible
        if mask.sum()<200:
            ahead.append((-1.,p,c))
            continue
        a=masked_contrast(rgb.reshape(rays.shape).astype('f'),mask)
        b=masked_contrast(query,mask)
        core=cv2.erode(mask.astype('u1'),np.ones((3,3),'u1')).astype(bool)
        valid=core&(np.abs(a)>.12)
        elevated=valid&(depth*rays[:,:,2]>-.96)
        far=valid&(depth>23.)
        def corr(v):return (correlation(a,b,v)or 0.) if np.sum(v)>86 else 0.
        score=.44*corr(elevated)+.41*corr(far)+.15*corr(valid)
        ahead.append((score,p,c))
    return sorted(ahead,key=lambda t:-t[0])

def competing(scene,sw,pose):
    opts=shifts(scene,pose['eye'])
    origin=np.asarray(pose['eye'])
    if len(opts)==0:return []
    return skyline(scene,sw,pose,[(origin,1.),*opts])

from functools import lru_cache

@lru_cache(maxsize=1)
def network_segments():
    from Field.roads import read_vehicle_paths
    vertices,edges,_=read_vehicle_paths()
    a,b=zip(*[(vertices[p],vertices[q])for p,q in edges if p<q])
    x=np.array(a,dtype='f');delta=np.array(b,dtype='f')-x
    dist=np.linalg.norm(delta[:,:2],axis=1)
    return x,delta,dist

def direction(eye):
    x,d,length=network_segments()
    a=np.asarray(eye)
    # Use the nearest segment on the same level. No sequence of graph edges is assumed.
    u=np.clip(np.einsum('ij,ij->i',d[:,:2],a[:2]-x[:,:2])/length**2,0.,1.)
    z=x+u[:,None]*d
    gap=z-a
    gap[:,2]+=1.55;gap[:,2]*=2.5
    error=np.einsum('ij,ij->i',gap,gap)
    i=np.argmin(error)
    if error[i]>20.**2:return
    return d[i]/length[i]

def axis_shifts(scene,eye,span=24.,step=1.):
    v=direction(eye)
    if v is None:return []
    q=np.arange(-span,span+.001,step);q=q[abs(q)>=3.6]
    candidate=np.asarray(eye)+q[:,None]*v
    p=np.vstack([eye,candidate])
    p[:,2]+=1.4
    _,d=scene.sample(p,np.broadcast_to(np.array([0.,0.,-1.],'f'),p.shape))
    height=limit(d[0]-1.4,1.42,1.67)
    p[:,2]+=height-d
    return [(e,0.)for e,depth in zip(p[1:],d[1:])if 1.5<depth<4.2]

def rank_axis(scene,sw,pose,options,az=448,search=11):
    from Field.context import directions,highpass
    from Field.rings import polar
    if not options:return []
    lat=np.linspace(.142,-.145,21,dtype='f')
    rays=directions(pose['heading']+np.arange(az)*math.tau/az,lat)
    query,visible=polar(sw.images,sw.angles,pose['pitch'],az,lat)
    directions3=rays.reshape(-1,3)
    y=highpass(query)
    from scipy.ndimage import gaussian_filter
    eye=np.stack([a for a,r in options])
    origins=np.broadcast_to(eye[:,None,:],(len(eye),len(directions3),3))
    rgb,dep=scene.sample(origins.reshape(-1,3),np.broadcast_to(directions3,origins.shape).reshape(-1,3))
    depth=dep.reshape(len(eye),len(lat),az)
    img=rgb.reshape(*depth.shape,3).astype('f')@np.array([.30,.55,.15],'f')
    valid=(depth>8.)&(depth<149.)&visible[None,:,:]
    weight=valid.astype('f')
    def avg(a,sigma):
        def g(x):return gaussian_filter(x,(0,sigma,sigma),mode=('nearest','nearest','wrap'))
        return g(weight*a)/g(weight).clip(.01)
    x=avg(img,.58)-avg(img,2.1)
    x/=np.sqrt(avg(x*x,2.8)+4.)
    span=round(search*az/360.)
    # For successive mesh points on a bend the bearing tends to change as well.
    # A shift of the observed ring by k columns adds k * 2pi / az to the absolute heading.
    offsets=np.arange(-span,span+1)
    query_shifts=np.stack([np.roll(y,k,axis=1)for k in offsets]).reshape(len(offsets),-1)
    query_power=(query_shifts**2).T.copy()
    def corr(m):
        dot=(x*m).reshape(len(eye),-1)@query_shifts.T
        return dot/np.sqrt((x*x*m).sum((1,2))[:,None]*(m.astype('f').reshape(len(eye),-1)@query_power)+.0001)
    keep=valid&(np.abs(x)>.105)
    elevated=keep&(depth*rays[None,:,:,2]>-1.)
    scores=.55*corr(elevated)+.45*corr(keep)
    pick=np.argmax(scores,axis=1)
    values=np.max(scores,axis=1)
    return [(float(values[i]),options[i][0],angle(pose['heading']+int(offsets[pick[i]])*math.tau/az))for i in np.argsort(-values)]

def examine(scene,sw,match,area,ok,expected_time):
    """Consider label-free translations on the same road. Keep compatible earlier decisions separate."""
    started=time.perf_counter()
    if hasattr(sw,'original')or expected_time<.5 or not area:return None
    r=match['checks'][-1]
    if not r or not r['accepted']or r['ratio']<.31:return None
    witnesses=area.get('witnesses')
    if not witnesses:return None
    # Ground dominates the spherical match, or a middle distance band matches independently.
    dominant=witnesses[2]['pixels']<3000 and witnesses[3]['pixels']>19000
    mid=area['range'][1]or 0.
    if not dominant and (ok or mid<.49):return None
    p=np.asarray(match['eye']);plan=[]
    labels=[];veto=False
    def add(a,h,s):
        if xy(a,p)<2. and abs(angle(h-match['heading']))<.03:return
        if any(xy(a,e.eye)<1.9 and abs(angle(h-e.heading))<.035 for e in plan):return
        plan.append(Hit(0,a.tolist(),h,s))
    if ok:
        if area['total']>.72 and r['ratio']>.98:return None
        alts=competing(scene,sw,match)
        if not alts:return None
        best,point,_=alts[0]
        base=next(q[0]for q in alts if q[2]==1.)
        labels.append(dict(method='translated',original=scale(base),leader=scale(best),alternatives=len(alts)))
        if best<base+.065 or best<.315:return None
        add(point,match['heading'],best)
        veto=True
    elif expected_time>1.3 and (mid>.46 or area['total']>.41):
        options=axis_shifts(scene,p,span=19.,step=.5)
        if not options:return None
        candidates=rank_axis(scene,sw,match,options,az=576)
        labels.append(dict(method='axis',leader=scale(candidates[0][0]),alternatives=len(candidates)))
        for v,a,h in candidates[:6]:
            if v<.325:continue
            add(a,h,v)
    for hit in plan[:2]:
        if time.perf_counter()-started>expected_time-.6:break
        test=refine(scene,hit,sw.images,sw.angles,sw.pitch,maxiter=3)
        last=test['checks'][-1]
        if not test['accepted']or not last or last['ratio']<.86 or last['residual']>.4 or np.linalg.norm(last['shift'][:3])>.045:continue
        region=agreement(scene,test,sw)
        if not accepted_model(test,region)and not alternate_frames(scene,sw,test,region):continue
        if ok and (region['total']<area['total']-.01 or (region['range'][2]or 0.)<max(.4,(area['range'][2]or 0.)+.055)):continue
        test.update(disambiguation=labels,checked=scale(time.perf_counter()-started),previous=match['eye'])
        return test,region,True
    if veto:return dict(match,disambiguation=labels,rejection='contradictory_horizon'),area,False
    return None

def alternate_frames(scene,sw,test,region):
    """Check all the frames left out by the four-view geometric solve."""
    from Field.refine import geometric
    if len(sw.images)!=8 or (region.get('total')or 0.)<.54 or region['strong']<9:return False
    far=region['witnesses'][1]
    if far['confirmed']<3 or (far['total']or 0.)<.52:return False
    a=geometric(scene,test['eye'],test['heading'],test['pitch'],sw.images[1::2],sw.angles[1::2],width=416)
    test['additionalViews']=a
    return bool(a and a['accepted']and a['views']==4 and a['sectors']>=8 and a['ratio']>.91
          and a['inliers']>500 and a['residual']<.32 and np.linalg.norm(a['shift'][:3])<.045 and abs(a['shift'][3])<.006)
