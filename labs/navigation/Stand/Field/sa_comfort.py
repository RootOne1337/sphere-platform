"""Post-drive quality diagnostics without changing the existing arrival or lane verdicts."""
import re
from Field import *
from Field.sa_session import NATIVE
from Field.sa_roads import audit,road_nav,Axis
from Field.sa_passage import Passage
from Field.arc import Arc
from scipy.ndimage import gaussian_filter1d

def motion(x):
    # The observer's dispatch may be delayed by a frame. Use simulation time to
    # measure the physical trajectory, keeping real time for command deadlines.
    t=x[:,1]/1000.
    if len(x)<20 or t[-1]-t[0]<.95 or np.any(np.diff(t)<=0):return {}
    dt=.04;u=np.arange(t[0],t[-1],dt)
    cam=np.unwrap(np.arctan2(x[:,17],x[:,16]))
    body=np.unwrap(x[:,8])
    angle=np.rad2deg(np.interp(u,t,cam))
    b=np.rad2deg(np.interp(u,t,body))
    pos=np.c_[np.interp(u,t,x[:,2]),np.interp(u,t,x[:,3])]
    speed=np.linalg.norm(np.gradient(pos,dt,axis=0),axis=1)
    distance=np.linalg.norm(np.diff(pos,axis=0),axis=1).sum()
    y=gaussian_filter1d(angle,.07/dt,mode='nearest')
    angular=np.gradient(y,dt)
    # Count persistent direction changes by prominence, not every quantisation step.
    from scipy.signal import find_peaks
    peaks=np.sort(np.r_[find_peaks(y,prominence=5.)[0],find_peaks(-y,prominence=5.)[0]])
    flip=np.diff(peaks)*dt
    diff=np.diff(angle)
    return dict(seconds=scale(t[-1]-t[0]),distance=scale(distance),speed=stats(speed),
        cameraRate=stats(abs(angular)),peakFrame=scale(np.max(abs(np.diff(np.rad2deg(cam))))),
        bodyDeg=scale(abs(np.diff(b)).sum()),cameraDeg=scale(abs(diff).sum()),
        cameraDegPer100m=scale(abs(diff).sum()/max(distance,1.)*100.),
        directionChanges=int(len(peaks)),quickReversals=int((flip<.55).sum()),
        quickPerKm=scale((flip<.55).sum()/max(distance,1.)*1e3),frameStepMs=stats(np.diff(x[:,1])))

def bends(raw,x,graph):
    with road_nav()as nav:road,_=audit(raw,nav)
    ref=Arc(road['road'])
    axis=Axis(ref)
    _,along=Passage(axis,x[:,2:4])(axis,x[:,2:4])
    tr=graph['observedTurns']
    if not tr:return []
    centres=np.array([q['m']for q in tr])
    edge=(centres[1:]+centres[:-1])*.5
    yaw=np.rad2deg(np.unwrap(x[:,8]))
    camera=np.rad2deg(np.unwrap(np.arctan2(x[:,17],x[:,16])))
    arcs=[]
    for j,k in enumerate(centres):
        start=max(k-9.,edge[j-1]if j else 0.)
        end=min(k+9.,edge[j]if j<len(edge)else ref.total)
        idx=np.flatnonzero((along>=start)&(along<end))
        if len(idx)<6:continue
        pos=x[idx,2:4]
        s=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(pos,axis=0),axis=1))]
        if s[-1]<3.:continue
        a=np.searchsorted(s,1.45)
        b=np.searchsorted(s,s[-1]-1.45)
        if b<=a or len(pos)<=b+1:continue
        actual=math.degrees(angle(longitude(pos[b],pos[-1])-longitude(pos[0],pos[a])))
        def sweep(y):
            return scale(y[idx[-1]]-y[idx[0]]),scale(abs(np.diff(y[idx])).sum())
        heading,spin=sweep(yaw);net,swing=sweep(camera)
        arcs.append(dict(centre=k,nominal=tr[j]['deg'],legacy=tr[j]['net'],begin=scale(x[idx[0],0]),
            end=scale(x[idx[-1],0]),length=scale(s[-1]),trajectory=scale(actual),orientation=heading,turning=spin,
            camera=net,cameraTravel=swing,consistent=bool(actual*tr[j]['deg']>0.),
            continuous=bool(np.all(np.diff(idx)==1)),excess=scale(swing-abs(net))))
    return arcs

def check(name):
    if not re.fullmatch('delivery-[a-z]+',name):raise ValueError(name)
    src=NATIVE/f'{name}.json'
    summary=RESULTS/f'summary-sa-{name}.json'
    graded=read(summary)
    if graded['trace']!=digest(src):raise ValueError('Different trip')
    data=read(src)
    if 'transition'not in data or not graded.get('audit'):raise ValueError('No scooter trace')
    trace=np.array(data['skeleton'])
    x=trace[(trace[:,0]>=data['transition'])&(trace[:,0]<data.get('dismount',math.inf))&(trace[:,11]==1)]
    active=[(t,k)for t,k,s in data['keys']if s and k in ('a','d')and x[0,0]<=t<x[-1,0]]
    counter=sum(a[1]!=b[1]and b[0]-a[0]<.53 for a,b in zip(active,active[1:]))
    ride=motion(x)
    corners=bends(data,x,graded['audit']['graph'])
    result=dict(name=name,trace=graded['trace'],grade=digest(summary),arrived=graded['arrived'],
        input=dict(steeringPresses=len(active),reversedIn530ms=counter,
            compensated=sum('decided'in q for q in data['rows']),model=data['seed'].get('response')),
        ride=ride,turns=corners,approach=motion(trace[(trace[:,0]>=0.)&(trace[:,0]<data['mount'])]),
        limits='Observer after movement. Time windows do not overlap. Trajectory uses the first and last 1.45 m chords. A marked change needs at least 5 degrees of prominence. Quick means less than 550 ms. No Android motion reference.')
    if 'depart'in data and np.isscalar(data['depart']):
        result['exit']=motion(trace[trace[:,0]>=data['depart']])
    print(name,len(active),counter,ride.get('quickReversals'),ride.get('cameraDegPer100m'),
          [(w['centre'],w['trajectory'],w['excess']) for w in corners if not w['consistent']or w['excess']>60.],flush=True)
    save('sa-comfort-'+name,result)
    return result
if __name__=='__main__':
    for name in sys.argv[1:]:check(name)
