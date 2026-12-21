"""Lift repeatable image features to the map via visible texture coordinates.
Score only physically compatible pairs of bearings. A pose is never accepted at this stage.
"""
from Field.sa_texture import *
from Field.ray_bank import sc
from Field.surfaces import LINKS,CODES
from Field.votes import solve
from scipy.spatial.transform import Rotation
from functools import lru_cache
from contextlib import closing
import gzip

@lru_cache(maxsize=256)
def faces(mid,key):
    with closing(scene_db())as db:
        raw=db.execute('select glb from model where id=?',(int(mid),)).fetchone()
        rows=db.execute('select x,y,z,qx,qy,qz,qw from instance where model=? order by id limit 85',(int(mid),)).fetchall()
    if not raw or not rows or len(rows)>=85:return
    parts=sc.mesh_primitives(gzip.decompress(raw[0]))
    candidates=[(xyz[tri],uv[tri])for xyz,uv,tri,mat in parts if mat==key]
    if not candidates:return
    xyz,uv=map(np.vstack,zip(*candidates))
    if len(uv)>6500:return
    # Tile the 2-D feature in texture space. Only retain triangles of finite,
    # non-degenerate area, and skip arbitrarily repeated asphalt or long fences.
    lo=np.floor(uv.min(1)).astype('i4');hi=np.floor(uv.max(1)).astype('i4')
    span=hi-lo+1
    take=(span[:,0]*span[:,1]<=96)
    p=uv[:,1:]-uv[:,:1]
    det=p[:,0,0]*p[:,1,1]-p[:,0,1]*p[:,1,0]
    take&=(abs(det)>1.e-6)
    if not take.any():return
    xyz=xyz[take];uv=uv[take];lo=lo[take];span=span[take];p=p[take]
    total=span[:,0]*span[:,1]
    if total.sum()>11000:return
    which=np.repeat(np.arange(len(span)),total)
    offset=np.arange(len(which))-np.repeat(np.cumsum(total)-total,total)
    shift=lo[which]+np.column_stack([offset%span[which,0],offset//span[which,0]])
    inv=np.linalg.inv(p)[which]
    entries=np.asarray(rows)
    return shift-uv[which,0],inv,xyz[which],Rotation.from_quat(entries[:,3:]).as_matrix(),entries[:,:3]

def locations(point,item):
    delta,inv,xyz,rot,centre=item
    xy=np.einsum('ij,ijk->ik',delta+point,inv)
    take=(xy>=-.002).all(1)&(xy.sum(1)<=1.002)
    if not take.any():return
    w=xy[take]
    local=np.einsum('ij,ijk->ik',np.c_[1.-w.sum(1),w],xyz[take])
    if len(local)*len(rot)>280:return
    result=(local@rot.transpose(0,2,1)+centre[:,None,:]).reshape(-1,3)
    return result[np.unique(np.round(result,2),axis=0,return_index=True)[1]]

def matches(bank,raw,max_mats=22):
    rays=raw['rays'];scores=raw['v'];idx=raw['ix']
    top=idx[:,0];strength=scores[:,0];margin=strength-scores[:,1]
    material=bank.material[top]
    voted=rank(bank,rays,idx,scores)
    names=[];positions=[];weights=[]
    for mat,v,n,mids in voted['textures'][:max_mats]:
        if n<3 or len(mids)>9:continue
        indexes=np.flatnonzero((strength>=.835)&(material==mat))
        if not len(indexes):continue
        key=bank.index['keys'][mat]
        for mid in mids:
            if not 0<bank.counts.get(mid,0)<=84:continue
            item=faces(mid,key)
            if not item:continue
            for i in indexes[np.argsort(-margin[indexes])[:50]]:
                where=locations(bank.uv[top[i],:2],item)
                if where is None:continue
                names.extend([i]*len(where));positions.extend(where)
                reliability=(strength[i]-.82)**2*(margin[i]+.014)**1.35/math.sqrt(len(where))
                weights.extend([reliability]*len(where))
    if len(names)<6:return
    ids=np.array(names);p=np.asarray(positions)
    return ids,p,rays[ids],np.array(weights),strength[ids]

def query_pose(bank,raw):
    t=time.perf_counter()
    data=matches(bank,raw);duration=scale(time.perf_counter()-t)
    if not data:return [],[0,duration,0]
    r=solve(data,limit=9)
    return r,[len(data[0]),duration,scale(time.perf_counter()-t-duration)]

class Offline:
    def __init__(self):
        self.index=read(LINKS)
        arrays=np.load(CODES,allow_pickle=False)
        self.material=arrays['material'];self.uv=arrays['uv']
        with closing(scene_db())as db:self.counts=dict(db.execute('select model,count(*)from instance group by model'))

def inspect(bank,key):
    path=CACHE/f'{key}-material-wide-v1.npz'
    if not path.exists():return
    with np.load(path,allow_pickle=False) as raw:
        if str(raw['source'])!=digest(NATIVE/f'{key}-ring.npz'):raise ValueError('Different input')
        jobs,info=query_pose(bank,raw)
        t=next(p for p in read(NATIVE/f'{key}-truth.json')['skeleton']if p[0]>=0)
        print(key,info,len(jobs),[(j['matches'],round(math.dist(j['eye'],t[13:16]),1),round(math.degrees(angle(j['heading']-t[9])),2))for j in jobs[:3]],flush=True)
if __name__=='__main__':
    bank=Offline()
    for name in sys.argv[1:]or [f'offset-{k:02d}'for k in range(14)]+[f'district-{k:02d}'for k in range(24)]:
        inspect(bank,name)
