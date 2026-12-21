"""Check a plan against the local mesh and paint, including nine points on the scooter."""
from Field import *
from Field.outer import inspect as paint_inspection,Axis
from Field.lanes import level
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


def passes(report):
    return not any(report[k]for k in ('graphOverlap','axisOverlap','unsupported','outerCross','missingOuter'))

def inspected(streets,ride,meta):
    before=time.perf_counter()
    report=shape(streets,ride,meta)
    meta['clearance']=report
    meta['preflight']=scale(time.perf_counter()-before)
    if not passes(report):
        raise ValueError('Unconfirmed lane or support '+str({k:v for k,v in report.items()if k in ('graphOverlap','axisOverlap','unsupported','outerCross','missingOuter')and v}))
    return report
