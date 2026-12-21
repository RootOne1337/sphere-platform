"""Gravity-aware two-ray pose proposals. Verification still happens on unseen pixels."""
from Field.word_probe import *

def support(hyp,P,D):
    # Vectorized ray alignment; no absolute orientation or camera height supplied.
    a,b,c=hyp[:,:3].T
    co,si=np.cos(hyp[:,3]),np.sin(hyp[:,3])
    x,y,z=P.T
    i,j,k=D.T
    # (P-E) dot Rz(h) D and length of P-E without a K x N x 3 array.
    pr=np.stack((co,si,np.ones(len(hyp)),-a*co-b*si,a*si-b*co,-c),1)
    mat=np.stack((x*i+y*j,y*i-x*j,z*k,i,j,k))
    dot=pr@mat
    d2=(P**2).sum(1)[None,:]+(hyp[:,:3]**2).sum(1)[:,None]-2*(hyp[:,:3]@P.T)
    return (dot>0)&(d2>1.)&(d2<=160.**2)&(dot**2>d2*(math.cos(.034)**2))

def refine_pose(guess,P,D,good):
    co=math.cos(guess[3]);si=math.sin(guess[3])
    rays=D[good]@np.array([[co,si,0.],[-si,co,0.],[0,0,1.]])
    rel=P[good]-guess[:3]
    side=unit(np.cross(rays,[0,0,1]))
    A=np.stack((side,np.cross(side,rays)),axis=1)
    depth=np.linalg.norm(rel,axis=1)
    X=np.column_stack(((A/depth[:,None,None]).reshape(-1,3),np.einsum('ijk,ik->ij',A,np.cross([0,0,1],rays)).ravel()))
    Y=(np.einsum('ijk,ik->ij',A,rel)/depth[:,None]).ravel()
    dx=np.linalg.lstsq(X,Y,rcond=None)[0]
    return guess+dx if np.linalg.norm(dx[:3])<3 and abs(dx[3])<.13 else guess

def solve(data,limit=28,extra=()):
    q,P,D,w,sim=data
    coords=regions(P,w)[:limit]
    coords=list(extra)+coords
    tree=cKDTree(P[:,:2])
    ranked=[]
    for point in coords:
        sel=np.array(tree.query_ball_point(point[:2],93.),dtype=int)
        if len(sel)<7:continue
        if len(sel)>380:sel=sel[np.argsort(-w[sel])[:380]]
        loc=P[sel];rays=D[sel];a=w[sel]
        proposed=pair_candidates(loc,rays,a,cap=18000)
        proposed=proposed[np.linalg.norm(proposed[:,:2]-point[:2],axis=1)<105]
        if len(proposed)==0:continue
        covered=[]
        for start in range(0,len(proposed),512):
            choices=proposed[start:start+512]
            mask=support(choices,loc,rays)
            counts=mask.sum(1)
            best=np.argpartition(-counts,min(6,len(counts)-1))[:7]
            for i in best:
                if counts[i]<5:continue
                covered.append((int(counts[i]),choices[i]))
        goals=[]
        for _,raw in sorted(covered,key=lambda x:-x[0]):
            if any(math.dist(h[:3],raw[:3])<1.6 and abs(angle(h[3]-raw[3]))<.12 for h in goals):continue
            goals.append(raw)
            h=raw
            for _ in range(2):
                use=support(h[None,:],loc,rays)[0]
                if use.sum()<5:break
                h=refine_pose(h,loc,rays,use)
            use=support(h[None,:],loc,rays)[0]
            unique=len(np.unique(q[sel[use]]))
            if unique<5:continue
            directions=np.arctan2(rays[use,1],rays[use,0])
            sectors=len(np.unique(np.floor(directions*6/math.pi)))
            patches=len(np.unique(np.floor(loc[use]/1.3),axis=0))
            value=math.sqrt(unique*patches)*min(1.,.34+.16*sectors)
            ranked.append(dict(eye=h[:3].tolist(),heading=float(angle(h[3])),matches=unique,patches=patches,sectors=sectors,value=scale(value)))
            if len(goals)>=5:break
    results=[]
    for item in sorted(ranked,key=lambda a:-a['value']):
        if any(math.dist(item['eye'],g['eye'])<4. for g in results):continue
        results.append(item)
        if len(results)==10:break
    return results

def cached(name):
    archive=np.load(CACHE/f'landmarks-{name}.npz')
    return tuple(archive[k]for k in ('queries','xyz','dirs','weight','similarity'))
if __name__=='__main__':
    for name in sys.argv[1:]:
        data=cached(name)
        t=time.perf_counter();v=solve(data)
        print(name,scale(time.perf_counter()-t),[(np.round(g['eye'],1).tolist(),g['matches'],g['sectors'])for g in v[:3]],flush=True)
        write(CACHE/f'votes-{name}.json',v)
