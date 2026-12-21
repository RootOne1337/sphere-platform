"""Calibrated pedestrian corridor with street crossings and a turn back in Arzamas."""
from Field.corridor import *
from scripts.pilot.world_map_lab.pedestrian_surface import FootSurface
from types import SimpleNamespace
from contextlib import contextmanager
ORIGIN=RUN/'cross-quarter-abcd'

@contextmanager
def original_surface(nav):
    surface=FootSurface(ORIGIN/'surface-overlay',SimpleNamespace(meta=nav.meta),pavement=True,check_visibility=False)
    try:yield surface
    finally:surface.close()

def path_guide():
    data=read(ORIGIN/'itinerary-api-long.json')['legs']
    joined=Arc([p for leg in data for p in leg['path']])
    turns=[np.asarray(cross['path']) for leg in data for cross in leg.get('crossings',[])]
    return joined,turns

def approved(surface,trace,crossings,step=5):
    errors=[];totals=Counter()
    for i in range(0,len(trace)-1,step):
        a,b=[np.array(trace[k][1:4]) for k in (i,min(i+step,len(trace)-1))]
        dist=xy(a,b)
        if dist<.0005:continue
        row=surface._measure(a,b,samples=4)
        if row['bodyIntersections']:flag='obstacle'
        elif not continuous_floor(row):flag='missing'
        elif not surface.sweep_route(a,b,crossings,None):flag='outside'
        elif any(surface_kind(p)=='road' for p in row['profile']):flag='crossing'
        else:flag='pavement'
        totals[flag]+=dist
        if flag not in ('crossing','pavement'):
            errors.append((round(trace[i][0],3),round(trace[i][8],3),a.tolist(),flag))
    return dict(meters={k:round(v,3) for k,v in totals.items()},failures=len(errors),examples=errors[:12])

def follow(nav,surface,arc,goals,crossings,mode):
    t=time.perf_counter()
    if mode=='center':arc,goals=centered(nav,arc,goals)
    def control(arc,goals):
        agent=Walker(arc,goals)
        agent.slide=True
        return agent
    trace,r=run(nav,arc,goals,control)
    r.update(calculation=scale(time.perf_counter()-t),grade=approved(surface,trace,crossings),guided=True)
    print(mode,r['result'],r['distance'],r['progress'],r['plan'],len(r['visits']),r['deflections'],r['grade']['meters'],r['grade']['failures'],r['calculation'],flush=True)
    print('last',trace[-1][:6],'issues',r['grade']['examples'][:3])
    save_run('quarter-'+mode,r,trace,arc.p)
    return r
if __name__=='__main__':
    with walking_mesh()as nav,original_surface(nav)as surface:
        src,crossings=path_guide()
        path=src.p+src.p[-2::-1]
        ar=Arc(path)
        goals=target_stations(ar,10,10204)
        goals[5]=src.total
        for mode in ('base','center'):
            follow(nav,surface,ar,goals,crossings,mode)
