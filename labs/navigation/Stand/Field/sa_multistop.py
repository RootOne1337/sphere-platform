"""Specify a reproducible route with several optional check-ins from a successful plan.
Only coordinates supplied by this fixture enter dispatch. No playback of rider poses.
"""
from Field.sa_kerbs import *
from Field.sa_clearance import inspected
from Field.sa_roads import audit
from Field.arc import Arc

TASKS=RESULTS/'summary-sa-multistop.json'
INCLINE=RESULTS/'summary-sa-incline-v2.json'
RETURNS=RESULTS/'summary-sa-visits-v2.json'
BRIDGES=RESULTS/'summary-sa-bridge-commands-v2.json'
def locations(ride,n):
    if not 0<=n<=30:raise ValueError(n)
    points=[]
    for s in np.linspace(37.,ride.total-37.,n+2)[1:-1]:
        candidates=np.arange(s-22.,s+22.1,1.)
        def penalty(q):
            dh=abs(angle(ride.heading(q+9,4.)-ride.heading(q-9,4.)))
            return dh+.002*abs(q-s)
        k=min(candidates,key=penalty)
        points.append(np.round(ride.at(k),2).tolist())
    return points

def prepare(pairs=((45,10),(18,7),(20,6),(26,10),(27,9),(31,5),(22,7),(46,8)),*,factory=Streets,dest=TASKS):
    if dest.exists():raise FileExistsError(dest)
    rows=[]
    with road_nav() as mesh,walking_mesh()as nav,pavement(nav)as surface:
        roads=factory(mesh);volumes()
        for k,n in pairs:
            start,vehicles,goals=inputs(k)
            row=dict(id=k,via=n,ready=False)
            try:
                # The first endpoint-only plan defines the route a user wishes to pass through.
                p,l,a=roads.solve(nav,surface,start,vehicles,goals)
                checked=inspected(roads,l,a)
                row['initial']=checked;row['metres']=scale(l.total)
                coords=locations(l,n)+goals
                row['destinations']=coords
                # Independently solve the actual command, with the inventory in reverse.
                path,line,meta=roads.solve(nav,surface,start,list(reversed(vehicles)),coords)
                inspected(roads,line,meta)
                rr,data=audit(dict(label='network',meta=meta),mesh)
                error=[line.project(p,near=0.,back=0.,ahead=line.total)[0]for p in coords[:-1]]
                if xy(path['end'],goals[-1])>.015 or path['vehicle']!=p['vehicle']or max(error,default=0.)>1.8:raise ValueError('Waypoint moved')
                if len(meta['drivingMarks'])!=n or any(d<=0 for d in np.diff(meta['drivingMarks'])):raise ValueError('Unordered marks')
                row.update(ready=True,planning=meta['planning'],preflight=meta['preflight'],length=scale(line.total),
                           deviation=stats(error),nodes=len(rr['road']),angles=meta['clearance']['turns'])
            except ValueError as ex:row.update(reason=str(ex)[:195])
            print(k,n,row['ready'],row.get('planning'),row.get('preflight'),row.get('reason'),flush=True)
            rows.append(row)
    write(dest,dict(map=REV,survey=digest(MANIFEST),cases=rows,planner=factory.__name__,
          limits='Diagnostic check-ins chosen from initial endpoint-only plans. Re-solving includes all coordinates and a revised inventory order. This measures planning only.'))
def command(k,*,bridges=False):
    found=[]
    for src in ([BRIDGES,RETURNS,INCLINE,TASKS] if bridges else [TASKS]):
        tasks=read(src)
        if tasks['map']!=REV or digest(MANIFEST)!=tasks['survey']:raise ValueError('Different map')
        found.extend(row['destinations']for row in tasks['cases']if row['id']==k and row['ready'])
    if len(found)!=1:raise ValueError('No unambiguous registered route')
    return found[0]
if __name__=='__main__':
    if sys.argv[1:]==['incline']:
        from Field.sa_corridors import NetworkAlternatives
        prepare([(14,10)],factory=NetworkAlternatives,dest=INCLINE)
    elif sys.argv[1:]==['returns']:
        from Field.sa_corridors import NetworkAlternatives
        prepare([(9,10),(38,8)],factory=NetworkAlternatives,dest=RETURNS)
    elif sys.argv[1:]==['bridges']:
        from Field.sa_corridors import NetworkAlternatives
        prepare([(17,10),(0,9),(12,6),(29,10),(30,8)],factory=NetworkAlternatives,dest=BRIDGES)
    else:prepare()
