"""Cross-check every batch against the previous branching implementation on the same input."""
import time,sys
import numpy as np
from Field import RESULTS,REV,scale,read,write,digest,SOURCE
from Field.sa_span_batch import supported as fast,pack
from Field.sa_span import Surface
from Field.sa_checks import supported
from Field.sa_kerbs import inputs,walking_mesh,pavement,road_nav
from Field.sa_multistop import command
from Field.sa_corridors import NetworkAlternatives
from Field.sa_clearance import inspected
from Field.sa_relax import fallback
from Field.sa_buffer import improve


def compare(network,pts):
    basic=supported(network.base,pts)
    at=time.perf_counter()
    first=network.reference_batch(pts)
    mid=time.perf_counter()
    second=fast(network,pts)
    end=time.perf_counter()
    if not np.array_equal(first,second):
        j=int(np.flatnonzero(first!=second)[0])
        raise ValueError((pts[j],first[j],second[j]))
    return first,[len(pts),int(second.sum()),int((second&~basic).sum()),mid-at,end-mid]


def edge_probes(src):
    _,_,geometry,owners,_,_=pack(src)
    # Ground and deck references include original joins between road and slab.
    rng=np.random.default_rng(5764)
    for select in (owners>=0,owners<0):
        indices=np.flatnonzero(select)
        t=geometry[rng.choice(indices,min(len(indices),1200),replace=False),0]
        for eps in (0.,.84999999,.85,.85000001,-.84999999,-.85,-.85000001,5.,-6.):
            p=t[:,:3].copy()
            delta=rng.uniform(-.35,.35,p.shape)
            delta[:,2]=eps
            yield p+delta


def report(rows):
    a,b,c,d,e=np.sum(rows,axis=0)
    return dict(batches=len(rows),points=int(a),supported=int(b),additional=int(c),
                original=scale(d),compiled=scale(e),factor=scale(d/max(e,1.e-6)))


def run(label):
    output=RESULTS/f'summary-sa-span-kernel-{label}.json'
    if output.exists():raise FileExistsError(output)
    cases=[]
    with road_nav() as mesh,walking_mesh()as nav,pavement(nav)as surface:
        roads=NetworkAlternatives(mesh)
        span=roads.mesh
        if type(span)is not Surface:raise TypeError(type(span))
        begin=time.perf_counter()
        fast(span,np.array([[0.,0.,0.]]))
        warm=time.perf_counter()-begin
        edges=report([compare(span,p)[1]for p in edge_probes(span.extra)])
        print('edges',edges,flush=True)
        all_metrics=[]
        metrics=[]
        def checked(p):
            first,row=compare(span,p)
            metrics.append(row)
            return first
        span.supported_batch=checked
        for k in (38,9,14,17,0,12,29,30,45,18,20,26,27,31,22,46):
            origin,bikes,_=inputs(k)
            goals=command(k,bridges=True)
            metrics.clear()
            path,line,meta=roads.solve(nav,surface,origin,bikes,goals)
            inspected(roads,line,meta)
            line=fallback(roads,line,meta,goals[:-1])
            line=improve(roads,line,meta,goals[:-1])
            cases.append(dict(site=k,metres=scale(line.total),**report(metrics)))
            all_metrics.extend(metrics)
            print('match',k,cases[-1],flush=True)
        write(output,dict(map=REV,code=digest(SOURCE/'sa_span_batch.py'),warm=scale(warm),edge=edges,
            routes=report(all_metrics),cases=cases,disagreements=0,limits='Identical arrays including negatives. Times compare only support predicates on the same probes. JIT setup is separate.'))
        print('all',report(all_metrics),flush=True)


if __name__=='__main__':
    import psutil
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    run(sys.argv[1])
