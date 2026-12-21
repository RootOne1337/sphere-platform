"""Recognize linear strings of repeated scenery and search along them before rejecting an arc."""
from Field import *
from Field.sa_focus import plane,spaced,grid,ring,LAT,MID,FINE
from Field.periods import direction
from scipy.spatial import cKDTree
def clusters(src):
    pts=np.vstack(list(src.values()))
    scores=np.concatenate([1./np.sqrt(1.+np.arange(len(s))*.17)for s in src.values()])
    yaw=pts[:,3]
    x=np.column_stack([pts[:,:2],np.sin(yaw)*340.,np.cos(yaw)*340.,pts[:,2]*6.])
    zones=cKDTree(x).query_ball_point(x,48.)
    results=[]
    for j,k in enumerate(zones):
        if len(k)<3:continue
        pos=pts[k,:2]
        cov=np.cov(pos.T)
        val,vec=np.linalg.eigh(cov)
        if val[1]<7. or val[0]>.065*val[1]+.3:continue
        depth=np.ptp(pos@vec[:,1])
        if depth<8:continue
        a=np.sum(scores[k])
        score=(.25+np.log1p(a))*min(1.2,depth/19.)/np.sqrt(1.+val[0])
        results.append((score,j,k))
    out=[]
    for score,j,k in sorted(results,reverse=True):
        if any(xy(pts[j],c)<50. and abs(angle(pts[j,3]-c[3]))<.23 for c in out):continue
        out.append(pts[k[np.argmax(scores[k])]])
        if len(out)==160:break
    return out

def portions(poses,span=47.,step=.80):
    strips=[];used=[]
    for p in poses:
        if any(xy(p,r)<46 and abs(angle(p[3]-r[3]))<.18 for r in used):continue
        axis=direction(p[:3])
        if axis is None:continue
        used.append(p)
        along=axis[:2];normal=np.array([along[1],-along[0]])
        ds,dx=np.meshgrid(np.arange(-span,span+.01,step),[-.55,0.,.55])
        line=np.tile(p,(ds.size,1))
        line[:,:2]+=ds.reshape(-1,1)*along+dx.reshape(-1,1)*normal
        line[:,2]+=ds.ravel()*axis[2]
        strips.append(line)
        if len(strips)>=8:break
    return np.vstack(strips)if strips else None

def weigh(e):
    # A quiet patch of asphalt can score well over very few ray hits.
    # Prefer matches that also explain the texture of the wider visible scene.
    return (.40*e[:,0]+.4*e[:,2]+.20*e[:,3])*np.sqrt(np.maximum(0,e[:,7]))

def trace(scene,sw,src,measure):
    picks=clusters(src)
    if not picks:return []
    initial=plane(scene,np.stack(picks))
    q,e=measure(scene,sw,initial,216,MID,3)
    v=weigh(e)
    sub=portions(q[np.argsort(-v)[:24]])
    if sub is None:return []
    p,r=measure(scene,sw,plane(scene,sub),144,LAT,2)
    index=np.argsort(-weigh(r))
    centres=spaced(np.vstack([p[index[:86]],p[:36]]),26,.94,5.)
    local=plane(scene,grid(centres,ring(.31,True)))
    y,s=measure(scene,sw,local,320,FINE[::2],1)
    ranked=np.stack([y[np.argsort(-k)[:24]]for k in (weigh(s),s[:,0],s[:,3])],1)
    return spaced(ranked.reshape(-1,6),10,.62,4.)
