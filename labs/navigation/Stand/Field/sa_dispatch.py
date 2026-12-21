"""Plan a transfer using a camera estimate, an inventory and ordered XYZ destinations.
No mission fixture or simulator telemetry is accepted here. Routes are directional. A destination
outside the currently mapped road / footway domain must be rejected before the first key.
"""
from Field.sa_transfers import right, surface_height
from Field.sa_vision import bearing
from Field.arc import Arc
from Field.sa_pavement import type_at
from Field.sa_solids import volumes
from Field import *

ROADS=('outer-city','outer-long')
def road_index():
    roads={}
    for label in ROADS:
        p=RUNS/(label+'.npz')
        with np.load(p,allow_pickle=False)as data:
            # Read the surveyed lane geometry, never any test motion trace.
            roads[label]=Arc(data['path'])
    return roads

def on_road(line,p):
    d,s,offset=line.project(p,near=0.,back=0.,ahead=line.total)
    if abs(line.at(s)[2]-p[2])>.95:raise ValueError('Different floor')
    return d,s,offset

def stops(line,marks,first,goal):
    from Field.sa_waypoints import fit
    d,last,side=on_road(line,goal)
    along=fit(line,marks,radius=1.8,start=first,end=last-6.)
    if along is None:raise ValueError('Unreachable or reversed sequence')
    pos=along[-1]if along else first
    if last-first<45 or last-pos<6 or not 1.85<side<10:
        raise ValueError('No exit to the destination on the right')
    return along,last

def point_on_side(nav,line,s,width):
    p=np.asarray(line.at(s))+width*right(line.heading(s,3.))
    return surface_height(nav,p)

def support(surface,a,b,*,road=False):
    if volumes().blocked([a,b]):return False
    r=surface._measure(a,b,samples=max(6,math.ceil(xy(a,b)/.32)+1))
    if r['bodyIntersections']:return False
    ok=('footpath','paving')
    if road:ok+=('road','overlap')
    return all(type_at(k)in ok for k in r['profile'])

def link(nav,surface,road,s,site,curb,first):
    for w in (3.47,3.27,3.70,3.06,3.91,4.1,4.45,4.95,5.55,6.45,7.35):
        q=s+(-2.3 if first else 3.25)
        if q<0 or q>road.total:continue
        try:p=point_on_side(nav,road,q,w)
        except ValueError:continue
        if not 1.0<=xy(site,p)<=21.:continue
        if not support(surface,p,site):continue
        if not support(surface,p,curb,road=True):continue
        return [site,p,curb]if first else [curb,p,site]
    raise ValueError('Access to the kerb not verified')

def lane(line,start,end,offset,parking):
    p=[]
    for q in np.linspace(start,end,1+math.ceil((end-start)/.83)):
        def ease(m):
            t=limit((m-1.)/15.,0.,1.)
            return 1.-t*t*(3.-2.*t)
        amount=offset*ease(q-start)+1.28*ease(end-q)
        point=np.asarray(line.at(q))+right(line.heading(q,3.))*amount
        p.append(point.tolist())
    p[0]=parking
    return Arc(p)

def dispatch(nav,surface,roads,origin,vehicles,goals):
    """First and last transfers on surveyed right-hand lanes with exact intermediate constraints."""
    tic=time.perf_counter()
    if not goals or len(goals)>32 or len(vehicles)>256:raise ValueError('Invalid command size')
    if np.asarray([origin,*vehicles,*goals],dtype=float).shape!=(1+len(vehicles)+len(goals),3)or not np.isfinite([origin,*vehicles,*goals]).all():
        raise ValueError('Invalid coordinates')
    origin=surface_height(nav,origin);last=surface_height(nav,goals[-1])
    options=[];reasons=[]
    for label,line in roads.items():
        for j,bike in enumerate(vehicles):
            if xy(bike,origin)>25.:continue
            try:
                d,start,offset=on_road(line,bike)
                if not .65<=offset<1.95:raise ValueError('Vehicle outside the chosen lane')
                marks,site=stops(line,goals[:-1],start,last)
                walk=link(nav,surface,line,start,origin,bike,True)
            except ValueError as ex:reasons.append((label,str(ex)));continue
            for gap in (7.,9.,11.,13.,15.,17.,19.,21.):
                end=min(site-gap,line.total)
                if end-start<35. or (marks and end-marks[-1]<3.):continue
                if abs(angle(line.heading(end+4.,3.)-line.heading(end-5.,3.)))>.265:continue
                park=(np.asarray(line.at(end))+1.28*right(line.heading(end,3.))).tolist()
                try:tail=link(nav,surface,line,end,last,park,False)
                except ValueError as ex:reasons.append((label,str(ex)));continue
                ride=lane(line,start,end,offset,bike)
                from Field.sa_waypoints import fit
                if fit(ride,goals[:-1],radius=1.8)is None:continue
                if volumes().blocked(ride.p,width=.49,top=1.79):
                    reasons.append((label,'Static obstacle on lane'))
                    continue
                cost=(length(walk)+length(tail))/1.55+ride.total/6.+8.
                options.append((cost,dict(label=label,vehicleIndex=j,start=float(start),end=float(end),
                    walk=walk,ride=ride,tail=tail,marks=marks)))
                break
    if not options:raise ValueError('No verified route '+str(reasons[:5]))
    cost,best=min(options,key=lambda pair:pair[0])
    path=dict(start=best['walk'][0],end=last,vehicle=best['walk'][-1],
              legs=[dict(path=p,length=length(p))for p in (best['walk'],best['ride'].p,best['tail'])])
    meta=dict(mode='walk-ride-walk',source='measured lane geometry',goal=goals,vehicleIndex=best['vehicleIndex'],
        origin=origin,vehicle=path['vehicle'],drop=best['tail'][0],alternatives=len(options),
        start=best['start'],end=best['end'],road=best['label'],drivingMarks=best['marks'],
        approach=scale(length(best['walk'])),departure=scale(length(best['tail'])),estimate=scale(cost),
        planning=scale(time.perf_counter()-tic))
    return path,best['ride'],meta
