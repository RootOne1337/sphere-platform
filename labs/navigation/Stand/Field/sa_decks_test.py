"""Check both sides of two missing bridges. Require actual COL3 box support by ID."""
from Field.sa_decks import Support,deck,volumes,projection,height
from Field.lanes import road_nav,read_vehicle_paths,level
from Field import RESULTS,save,scale,sys
import numpy as np
from collections import Counter

def example():
    tri=np.array([[[0.,0.,5.],[0.,2.,5.],[2.,0.,5.2]]])
    for q in (tri,tri[:,::-1]):
        p=projection(q)[0]
        assert abs(height(p,.75,.66)-5.075)<1.e-7
        assert height(p,1.9,1.)is None
        assert height(p,-.4,.15)is None

def assess(mesh,chain,v,offset):
    road=Support(mesh)
    samples=[];old=0;added=0;unseen=0;adjacent=0
    sources=Counter();error=[]
    for a,b in zip(chain,chain[1:]):
        p=np.array(v[a]);ab=np.array(v[b])-p
        d=np.linalg.norm(ab[:2])
        right=np.array([ab[1],-ab[0],0.])/d
        n=int(np.ceil(d/.5))
        for t in (np.arange(n)+.5)/n:
            r=p+t*ab+right*offset
            samples.append(r)
            known=level(mesh,r)
            new=level(road,r)
            if known is not None:old+=1
            if new is None:unseen+=1
            if new is not None and known is None:
                added+=1
                hits=[i for z,i in deck().verified(*r[:2])if abs(z-new)<1.e-6]
                if not hits:raise AssertionError('No matching oriented box')
                world=volumes()
                i=hits[0];sources[world.lookup[world.source[i]][0]]+=1
                local=(np.r_[r[:2],new]-world.center[i])@world.frame[i]
                if np.any(abs(local[:2])>world.radius[i,:2]+.002):raise AssertionError('Outside model')
                error.append(abs(abs(local[2])-world.radius[i,2]))
            beyond=r+right*(18.-offset)
            if any(abs(z-beyond[2])<.85 for z,b in deck().verified(*beyond[:2])):adjacent+=1
    return dict(count=len(samples),previous=old,added=added,unsupported=unseen,offBridge=adjacent,models=dict(sources),
                maximumBoxResidual=max(error,default=None),offset=offset)

def run(version):
    example()
    v,e,_=read_vehicle_paths()
    routes=[[(132,182),(132,181),(132,180),(132,179),(148,49)],[(107,k)for k in range(118,129)]]
    with road_nav() as mesh:
        rows=[dict(start=keys[0],end=keys[-1],**assess(mesh,keys,v,offset))
              for chain in routes for keys in (chain,chain[::-1])for offset in (2.48,7.65)]
    for q in rows:print(q['start'],q['offset'],q['count'],q['previous'],q['added'],q['unsupported'],q['offBridge'])
    if any((q['maximumBoxResidual']or 0.)>.002 or q['offBridge']for q in rows):raise AssertionError('Boundary test')
    if not all(q['added']>250 for q in rows if q['offset']==2.48):raise AssertionError('Incomplete deck recovery')
    save('sa-decks-'+version,dict(index=deck().info,rows=rows,
        limits='2 surveyed bridges, both directions, 2 offsets. Deck validation against textured roads and COL3 box coordinates only. Outer lane existence, approach geometry, runtime traction and physical completion require further tests.'))

if __name__=='__main__':run(sys.argv[1])
