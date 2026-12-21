"""Propose poses from visible patch size and two known 3D surfaces. No current location input."""
from Field.sa_uv import *
from scipy.spatial import cKDTree
from Field.survey_grid import GRID
from Field.sa_seeds import cache

def size_pairs(P,D,sz,seed=8223,cap=300000):
    """Two gravity-oriented rays give up to two camera centres, with unknown absolute yaw."""
    n=len(P)
    if n<6:return np.empty((0,4))
    if n*(n-1)//2>cap:
        rng=np.random.default_rng(seed)
        i,j=rng.integers(n,size=(2,cap))
    else:i,j=np.triu_indices(n,1)
    hor=np.linalg.norm(D[:,:2],axis=1)
    u=D[:,:2]/hor[:,None];tan=D[:,2]/hor
    delta=P[i]-P[j]
    h=delta[:,2]
    base=np.linalg.norm(delta[:,:2],axis=1)
    c=np.einsum('ij,ij->i',u[i],u[j])
    s=tan[i]**2+tan[j]**2
    valid=(base>.75)&(abs(c)<.997)&(s>.002)
    i,j,h,base,c,s=[a[valid]for a in (i,j,h,base,c,s)]
    # z_i - z_j = tan(e_i) r_i - tan(e_j) r_j. Intersect this line with the planimetric constraint.
    a=tan[i]*h/s;b=-tan[j]*h/s
    f=tan[j]/np.sqrt(s);g=tan[i]/np.sqrt(s)
    A=f*f+g*g-2*c*f*g
    B=a*f+b*g-c*(f*b+a*g)
    C=a*a+b*b-2*c*a*b-base*base
    disc=B*B-A*C
    rows=[]
    for sign in (-1,1):
        t=(-B+sign*np.sqrt(np.maximum(0,disc)))/A
        ri=a+t*f;rj=b+t*g
        ok=(disc>0)&(ri>1.3)&(rj>1.3)&(ri<128)&(rj<128)
        left=ri/(hor[i]*sz[i]);right=rj/(hor[j]*sz[j])
        ok&=(left>.42)&(left<3.15)&(right>.42)&(right<3.15)&(left<right*2.15)&(right<left*2.15)
        if not ok.any():continue
        v=ri[ok,None]*u[i[ok]]-rj[ok,None]*u[j[ok]]
        gap=P[i[ok],:2]-P[j[ok],:2]
        yaw=np.arctan2(gap[:,1],gap[:,0])-np.arctan2(v[:,1],v[:,0])
        x,y=u[i[ok]].T;co=np.cos(yaw);si=np.sin(yaw)
        rays=np.c_[x*co-y*si,x*si+y*co,tan[i[ok]]]
        center=P[i[ok]]-ri[ok,None]*rays
        height=(center[:,2]>np.min(P[:,2])-17)&(center[:,2]<np.median(P[:,2])+5)
        rows.append(np.c_[center,np.arctan2(si,co)][height])
    return np.concatenate(rows)if rows else np.empty((0,4))

@lru_cache(maxsize=256)
def typical(mid,key):
    item=faces(mid,key)
    if not item:return
    delta,inv,xyz,rot,centre=item
    tangent=inv@(xyz[:,1:]-xyz[:,:1])
    area=np.linalg.norm(np.cross(tangent[:,0],tangent[:,1]),axis=1)
    return float(np.median(np.sqrt(area)))
class Patch:
    def __init__(self,bank):
        self.features=bank
        self.tree=cKDTree(np.load(GRID)['eyes']*[1.,1.,3.])
        self.weight=np.array([1.,1.,3.])
    def prepare(self,raw):
        bank=self.features;ix=raw['ix']
        chosen=rank(bank,raw['rays'],ix,raw['v'])['textures']
        most=[m for m,v,c,mids in chosen[:10]if (v>=16. and c>=6)or(v>=10. and c>=22)]
        if not most:return []
        data=matches(bank,raw,10)
        if not data:return []
        ids,pts,directions,weight,_=data
        picked=bank.material[ix[ids,0]]
        total=0;rows=[]
        for m in most:
            ii=picked==m
            if ii.sum()<7 or ii.sum()>16000:continue
            u=ids[ii];distinct=len(np.unique(u))
            if distinct<5:continue
            value=None
            for mid in bank.index['models'][int(m)][:5]:
                value=typical(mid,bank.index['keys'][int(m)])
                if value:break
            if not value or value<.08:continue
            permitted=min(625000 if distinct>=10 else 150000,1100000-total)
            if permitted<10000:break
            total+=min(permitted,int(ii.sum()**2/2))
            sz=201.*value*bank.uv[ix[u,0],2]/raw['s'][u,0]
            cand=size_pairs(pts[ii],directions[ii],sz,cap=permitted)
            if not len(cand):continue
            near=self.tree.query(cand[:,:3]*self.weight,distance_upper_bound=3.)[0]<3.
            cand=cand[near]
            if not len(cand):continue
            keys=np.rint(cand*[2,2,2,20]).astype('i8')
            code=(keys[:,0]*36000+keys[:,1])*3500*180+keys[:,2]*180+keys[:,3]
            _,idx,count=np.unique(code,return_index=True,return_counts=True)
            take=np.argsort(-count)[:440]
            rows.append(np.column_stack([cand[idx[take]],count[take],np.full(len(take),m)]))
        if not rows:return []
        return np.vstack(rows).astype('f')[:940]
    def search(self,sw):
        start=time.perf_counter()
        raw,elapsed=match(self.features,sw)
        candidates=self.prepare(raw)
        return candidates,dict(total=scale(time.perf_counter()-start),features=elapsed,proposals=len(candidates))

def study(proposer,name):
    origin=CACHE/f'{name}-material-wide-v1.npz'
    if not origin.exists():return
    with np.load(origin,allow_pickle=False)as data:
        if str(data['source'])!=digest(NATIVE/f'{name}-ring.npz'):raise ValueError('Input changed')
        tick=time.perf_counter()
        values=proposer.prepare(data)
        dt=scale(time.perf_counter()-tick)
        p=cache('patch1',name)
        if not p.exists():np.savez(p,points=np.array(values,'f').reshape(-1,6),origin=digest(origin),seconds=dt)
    if not len(values):return
    q=next(p for p in read(NATIVE/f'{name}-truth.json')['skeleton']if p[0]>=0)
    d=np.linalg.norm(values[:,:3]-q[13:16],axis=1)
    a=np.abs((values[:,3]-q[9]+math.pi)%math.tau-math.pi)
    j=int(np.argmin(d+21*a))
    print(name,len(values),dt,j,scale(d[j]),scale(math.degrees(a[j])),flush=True)
if __name__=='__main__':
    proposer=Patch(Offline())
    for name in sys.argv[1:]or [f'offset-{k:02d}'for k in range(14)]+[f'district-{k:02d}'for k in range(24)]:
        study(proposer,name)
