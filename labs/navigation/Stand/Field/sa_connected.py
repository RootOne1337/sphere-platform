"""Only compute requests from an independent list of parking and pavement locations.
Report the denominator and each rejection. No vehicle physics results in this report.
"""
from Field.sa_kerbs import *
from Field.outer import inspect as paint_inspection
from Field.arc import Arc
from Field.sa_dispatch import right
from Field.scooter import BIKE,HALF

def shape(network,ride,meta):
    nodes=[tuple(k)for k in meta['axis']['nodes']]
    ref,survey,_=network.paint.trace(nodes,network.v,network.mesh)
    positions=np.array(ride.samples(.57));n=len(positions)
    track=np.zeros((n,11))
    track[:,1:3]=positions[:,:2]
    h=np.array([ride.heading(t,1.6)for t in np.linspace(0,ride.total,n)])
    track[:,4]=h;track[:,7]=np.linspace(0,ride.total,n)
    signed=np.diff(np.unwrap(h))*180/math.pi
    paint=paint_inspection(track,ref,meta['axis']['sections'],survey)
    axis=Axis(ref)
    along=np.c_[np.cos(h),np.sin(h),np.zeros(n)]
    side=np.c_[np.sin(h),-np.cos(h),np.zeros(n)]
    def test(f,lat):
        p=positions+along*f+side*lat
        r=[axis.audit(p[j:j+400,:2])for j in range(0,n,400)]
        lateral=np.concatenate([q[0]for q in r])
        s=np.concatenate([q[1]for q in r])
        u=survey['s']
        ix=np.clip(np.rint((s-u[0])/(u[1]-u[0])).astype(int),0,len(u)-1)
        cover=survey['centerKnown'][ix]
        space=np.where(cover,lateral-survey['axis'][ix],np.inf)
        support=np.array([level(network.mesh,r)is not None for r in p])
        return lateral,space,cover,support
    evidence=[test(f,lat)for f in (-BIKE['size'][1]/2,0.,BIKE['size'][1]/2)for lat in (-HALF,0.,HALF)]
    lat,p,known,road=[np.stack([item[i]for item in evidence])for i in range(4)]
    d=ride.total/(n-1)
    def metres(q):return scale(q[1:].sum()*d)
    return dict(graphOverlap=metres(lat.min(0)<=0),axisOverlap=metres(p.min(0)<=0),unknown=metres(~known.any(0)),
        unsupported=metres(~road.all(0)),outerCross=paint['outside'],wobble=scale(abs(signed).max()/d),
        minimum=scale(lat.min()),turns=ride.turns(),missingOuter=paint['uncoveredCruise'])

def run(version,ids=()):
    if not re.fullmatch('[a-z0-9-]+',version):raise ValueError('Unsafe version')
    result=RESULTS/f'summary-sa-streets-{version}.json'
    if result.exists():raise FileExistsError(result)
    sites,plans=manifest()
    if not ids:ids=range(len(plans))
    cases=[]
    with road_nav() as mesh,walking_mesh()as nav,pavement(nav)as surface:
        network=Streets(mesh);volumes()
        for k in ids:
            origin,vehicles,goals=inputs(k)
            row=dict(index=k,plan=plans[k],connected=False,checked=False)
            try:
                path,ride,meta=network.solve(nav,surface,origin,vehicles,goals)
                audit=shape(network,ride,meta)
                good=not any(audit[p]for p in ('graphOverlap','axisOverlap','unsupported','outerCross','missingOuter'))
                if xy(path['end'],goals[-1])>.05 or path['vehicle']!=vehicles[plans[k]['pickup']]:
                    raise RuntimeError('Different endpoints')
                row.update(connected=True,checked=good,planning=meta['planning'],metres=scale(ride.total),road=audit,
                    nodes=len(meta['axis']['nodes']),approach=meta['approach'],tail=meta['departure'])
                print('route',k,'supported'if good else'uncertain',row['metres'],audit['turns'],row['planning'],flush=True)
            except ValueError as ex:
                row.update(reason=str(ex)[:230])
                print('declined',k,row['reason'],flush=True)
            cases.append(row)
    ok=[q for q in cases if q['connected']];checked=[q for q in ok if q['checked']]
    report=dict(version=version,source=digest(MANIFEST),cases=cases,links=network.links,
        total=len(cases),geometry=len(ok),checked=len(checked),sumMetres=scale(sum(q['metres']for q in checked)),
        planning=stats([q['planning']for q in ok]),limits='Planning only. Observer tests a rectangular vehicle footprint, static drive support and signed paint. Unmarked road sections remain approximate. No city drive or medium transfer guarantee.')
    write(result,report)
    print('planned',report['geometry'],report['checked'],report['total'],report['sumMetres'],flush=True)
    return report
if __name__=='__main__':run(sys.argv[1],list(map(int,sys.argv[2:])))
