"""Two bridges, opposing directions, two lane offsets and off-deck controls."""
from Field import *
from Field.sa_decks_test import example,road_nav,read_vehicle_paths
from Field.sa_span import Surface,span,volumes
from Field.sa_decks import Support
from Field.lanes import level
from collections import Counter

def check(mesh,chain,v,offset):
    road=Surface(mesh)
    old=Support(mesh)
    hits=Counter()
    outside=[];inside=[]
    samples=previous=observed=0
    for a,b in zip(chain,chain[1:]):
        p=np.array(v[a]);ab=np.array(v[b])-p
        d=np.linalg.norm(ab[:2])
        right=np.array([ab[1],-ab[0],0.])/d
        n=math.ceil(d/.5)
        for t in (np.arange(n)+.5)/n:
            samples+=1
            r=p+t*ab+right*offset
            seen=level(old,r)
            previous+=seen is not None
            support=level(road,r)
            if support is None:
                inside.append([round(x,3)for x in r])
                if seen is not None:raise AssertionError('Lost original support')
            else:observed+=1
            if seen is None and support is not None:
                source=next((mode,k)for h,mode,k in span().verified(*r[:2])if abs(h-support)<1.e-6)
                hits[source[0]]+=1
                if source[0]=='joint':
                    world=volumes();k=source[1]
                    local=(np.r_[r[:2],support]-world.center[k])@world.frame[k]
                    if np.max(abs(local)-world.radius[k])>.002 or abs(abs(local[2])-world.radius[k,2])>.002:
                        raise AssertionError('Joint not backed by physical surface')
            beyond=r+right*(18.-offset)
            if any(abs(h-beyond[2])<.85 for h,mode,k in span().verified(*beyond[:2])):
                outside.append([round(float(x),2)for x in beyond])
    return dict(start=chain[0],offset=offset,samples=samples,previous=previous,supported=observed,extra=dict(hits),
        gaps=len(inside),offLane=len(outside),examples=inside[:3],outside=outside[:3])

def run(version):
    example()
    v,e,_=read_vehicle_paths()
    routes=[[(132,182),(132,181),(132,180),(132,179),(148,49)],[(107,k)for k in range(118,129)]]
    with road_nav()as mesh:
        rows=[check(mesh,keys,v,offset)for chain in routes for keys in (chain,chain[::-1])for offset in (2.48,7.65)]
    for q in rows:print(q['start'],q['offset'],q['samples'],q['previous'],q['supported'],q['extra'],q['offLane'],q['outside'][:1],q['examples'][:1])
    save('sa-span-'+version,dict(index=span().info,rows=rows,
        scope='Point support, two original bridges with matching structural and visual surfaces. Off-lane controls at 18 m. No claim about markings or actual crossing.'))
    assert all(not q['offLane']for q in rows)
    assert all(not q['gaps']for q in rows if q['offset']==2.48)
if __name__=='__main__':run(sys.argv[1])
