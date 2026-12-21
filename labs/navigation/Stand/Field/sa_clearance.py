"""Check a plan against the local mesh and paint, including nine points on the scooter."""
from Field import *
from Field.outer import inspect as paint_inspection,Axis
from Field.sa_passage import Passage
from Field.sa_checks import supported,samples,reference
from Field.scooter import BIKE,HALF

def shape(network,ride,meta):
    ref,survey=reference(network,meta)
    positions,h,t=samples(ride,.57,1.6);n=len(positions)
    track=np.zeros((n,11))
    track[:,1:3]=positions[:,:2]
    track[:,4]=h;track[:,7]=t
    signed=np.diff(np.unwrap(h))*180/math.pi
    batch_lateral=Passage(Axis(ref),positions,complete=True)
    paint=paint_inspection(track,ref,meta['axis']['sections'],survey,projector=batch_lateral)
    axis=Axis(ref)
    along=np.c_[np.cos(h),np.sin(h),np.zeros(n)]
    side=np.c_[np.sin(h),-np.cos(h),np.zeros(n)]
    def test(f,lat):
        p=positions+along*f+side*lat
        lateral,s=batch_lateral(axis,p)
        u=survey['s']
        ix=np.clip(np.rint((s-u[0])/(u[1]-u[0])).astype(int),0,len(u)-1)
        cover=survey['centerKnown'][ix]
        space=np.where(cover,lateral-survey['axis'][ix],np.inf)
        support=supported(network.mesh,p)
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
