"""One bit per sidewalk cell records whether a ground patch was observed across foot width.
This cache is derived from static geometry, never from recorded odometry.
"""
from Field.reroute import *
from map_view import sc
import hashlib

WIDTH=.215
MAX_DIFF=.35
VERSION='surface-envelope-v1'

def key(graph):
    h=hashlib.sha256(graph.points.tobytes())
    h.update((REV+VERSION+str((WIDTH,MAX_DIFF))).encode())
    return CACHE/('foot-'+h.hexdigest()[:26]+'.npz')
def sample(points):
    d=np.array([[0,0,0],[WIDTH,0,0],[0,WIDTH,0],[-WIDTH,0,0],[0,-WIDTH,0]])
    cells=np.floor(points[:,:2]/256.).astype(int)
    tiles,counts=np.unique(cells,axis=0,return_counts=True)
    valid=np.zeros(len(points),dtype='u1')
    for (i,j),n in zip(tiles,counts):
        ix=np.flatnonzero((cells[:,0]==i)&(cells[:,1]==j))
        pos=points[ix];x=i*256;y=j*256
        scene=sc.Scene((x-1,x+257,y-1,y+257),REV,texture_limit=96)
        for group in range(0,n,16000):
            part=pos[group:group+16000];idx=ix[group:group+16000]
            rays=(part[:,None,:]+d[None,:,:]+[0.,0.,.70]).reshape(-1,3)
            down=np.zeros_like(rays);down[:,2]=-1.
            _,depth=scene.sample(rays.astype('f'),down.astype('f'))
            delta=depth.reshape(len(part),-1)-.70
            flat=(abs(delta)<=MAX_DIFF).all(1)&(np.ptp(delta,axis=1)<.27)
            valid[idx]=flat
        del scene
    return valid

def verified(graph):
    p=key(graph);n=len(graph.points)
    if p.resolve()!=p.absolute():raise RuntimeError('Unexpected cache redirect')
    if not p.exists():
        t=time.perf_counter();v=sample(graph.points)
        np.savez_compressed(p,support=np.packbits(v),size=n,rev=REV,seconds=scale(time.perf_counter()-t),hash=hashlib.sha256(v).hexdigest())
    with np.load(p)as m:
        v=np.unpackbits(m['support'])[:n]
        if len(v)!=n or str(m['rev'])!=REV or hashlib.sha256(v).hexdigest()!=str(m['hash']):raise ValueError('Ground data changed')
        summary=dict(cells=n,supported=int(v.sum()),hash=digest(p),offline=m['seconds'].item())
    matrix=diags(v.astype('f'))
    graph.weights=(matrix@graph.weights@matrix).tocsr()
    graph.weights.eliminate_zeros()
    return summary

def route_plan(nav,surface,graph,goals):
    fine=verified(graph)
    result,plans=safe_plan(nav,surface,graph,goals)
    return result,plans,fine

def test(k,n,nav,surface):
    old=number(k,n);fixture=read(RUNS/(old+'.json'))
    graph=Paths(nav,surface,fixture['design']['center'])
    plan,steps,meta=route_plan(nav,surface,graph,fixture['request'])
    print(k,'grid',meta['cells'],meta['supported'],meta['offline'],'plans',[(x['span'],x['risks'])for x in steps],flush=True)
    doc=dict(id=k,plan=bool(plan),overlay=meta,steps=steps)
    if plan:
        line,goals=plan
        def factory(a,b):
            agent=Walker(a,b);agent.slide=True
            return agent
        trace,summary=physical(nav,line,goals,factory)
        audit_=audit(surface,[row[1:4]for row in trace],stride=3)
        job=save_run('safe-'+old,summary,trace,line.p,dict(surfaces=audit_,design=fixture['design'],request=fixture['request'],safety=doc))
        print(k,summary['result'],len(summary['visits']),summary['distance'],audit_['meters'],flush=True)
    write(RUNS/f'footprint-{k}.json',doc)

if __name__=='__main__':
    selected=list(map(int,sys.argv[1:]))or[4,2,18]
    with walking_mesh()as nav,pavement(nav)as surface:
        for i in selected:
            k,n,_=next(row for row in SCENARIOS if row[0]==i)
            test(k,n,nav,surface)
