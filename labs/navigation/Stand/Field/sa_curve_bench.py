"""Paired geometry checks before an engine drive, including all registered destinations."""
from Field import *
from Field.sa_multistop import command,TASKS,INCLINE,RETURNS,BRIDGES
from Field.sa_kerbs import road_nav,walking_mesh,pavement,inputs,volumes
from Field.sa_corridors import NetworkAlternatives
from Field.sa_smooth import checked as baseline
from Field.sa_relax import checked,fallback
from Field.sa_clearance import inspected,passes
from Field.sa_buffer import improve,stations
from Field.sa_lineclear import basis,covered
import copy,re

def assess(roads,line,meta,via,method):
    a=copy.deepcopy(meta)
    tick=time.perf_counter()
    planned=method(roads,line,a,via)
    q=improve(roads,planned,a,via)
    runtime=time.perf_counter()-tick
    audit=a['clearance']
    if not passes(audit):raise ValueError('Unsafe curve')
    p,f,r,t=basis(q,.295)
    bad=~covered(roads.mesh,p,f,r)
    h=np.unwrap(np.arctan2(f[:,1],f[:,0]))
    k=np.gradient(h)/t[1]
    dmin=float(stations(roads,q,a)[1].min())
    errors=[];progress=0.
    for point in via:
        d,new,_=q.project(point,near=progress,back=0.,ahead=q.total)
        if new-progress<2. or abs(point[2]-q.at(new)[2])>.95:raise ValueError('Invalid order or height')
        errors.append(d);progress=new
    return dict(metres=scale(q.total),time=scale(runtime),wobble=audit['wobble'],axis=scale(dmin),
        sharp=scale(np.max(np.abs(k))*180/math.pi),energy=scale(np.dot(k,k)*t[1]),
        maximum=audit['turns']['maxDeg'],unsupported=int(bad.sum()),samples=len(t),
        obstacles=bool(volumes().blocked(q.p,width=.49,bottom=.18,top=1.79)),
        maxError=scale(max(errors)),via=len(errors),radius=a['smoothing']['radius'],
        constraints=a['smoothing'].get('surfaceLimits',0),buffer=a['reserve']['applied'])

def run(name,combined=False):
    if not re.fullmatch('[a-z0-9-]+',name):raise ValueError(name)
    target=RESULTS/f'summary-sa-curves-{name}.json'
    if target.exists():raise FileExistsError(target)
    ids=[row['id']for src in [INCLINE,RETURNS,BRIDGES,TASKS]for row in read(src)['cases']if row['ready']]
    rows=[]
    with road_nav() as mesh,walking_mesh()as nav,pavement(nav)as surface:
        roads=NetworkAlternatives(mesh)
        for k in ids:
            start,vehicles,_=inputs(k)
            goals=command(k,bridges=True)
            _,line,m=roads.solve(nav,surface,start,vehicles,goals)
            first=inspected(roads,line,m)
            x=assess(roads,line,m,goals[:-1],baseline)
            y=assess(roads,line,m,goals[:-1],fallback if combined else checked)
            row=dict(id=k,originalPeak=first['wobble'],standard=x,local=y)
            rows.append(row)
            print(k,*[[v[h] for h in ('radius','wobble','energy','unsupported','maximum','constraints','time')]for v in (x,y)],flush=True)
    write(target,dict(cases=rows,commands=[digest(f) for f in [INCLINE,RETURNS,BRIDGES,TASKS]],
        combined=combined,method=digest(SOURCE/'sa_relax.py'),limits='Paired planning diagnostic only. Energy is integral of curvature squared in inverse metres, not actual steering or acceleration. The fine support samples are additional to the standard 9-point clearance check.'))

if __name__=='__main__':
    import psutil
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    run(sys.argv[1],combined=sys.argv[2:]==['--combined'])
