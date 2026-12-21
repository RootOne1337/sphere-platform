"""Recover driveable bridge decks when the old mesh treats their COL boxes as obstacles.

A slab alone is insufficient. A point needs both the top of an actual COL box
and a separately reviewed carriageway texture at the same XY and height.
The geometry builder's generous boxes around spheres are explicitly excluded.
"""
import math
import struct
import numpy as np
from Field import NET,CACHE,REV,read,write,digest,Path
from Field.sa_solids import volumes
from functools import lru_cache

ROAD=NET/'world-geometry.bin'
ROOT=CACHE/'deck-v1'
DATA=ROOT/'deck.npz'
INFO=ROOT/'deck.json'
CELL=8
def drive_triangles():
    groups=[]
    fmt=struct.Struct('<II4f')
    with ROAD.open('rb') as f:
        if f.read(8)!=b'BRGEO1\0\0':raise ValueError('Geometry header')
        while b:=f.read(24):
            kind,n,*box=fmt.unpack(b)
            if kind>5 or n<1 or n>1000000:raise ValueError('Bad geometry group')
            if kind==3:
                data=f.read(36*n)
                if len(data)!=36*n:raise ValueError('Short geometry')
                groups.append(np.frombuffer(data,'<f4').reshape(n,3,3))
            else:f.seek(n*36,1)
        if f.tell()!=ROAD.stat().st_size:raise ValueError('Geometry end')
    tri=np.vstack(groups)
    cross=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    # Winding conventions differ between tiles. Exclude kerb walls and steep surfaces.
    z=abs(cross[:,2])
    return tri[(z>.002)&(np.linalg.norm(cross[:,:2],axis=1)<.27*z)]

def bridge_tops(solids):
    # Work in the model's oriented frame, including tilted piers and approach ramps.
    sel=(solids.up[:,2]>.975)&(solids.radius[:,:2].min(1)>.91)&(solids.radius[:,:2].max(1)>2.)
    corners=np.array([[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]],'d')
    vec=corners[None,:,:]*solids.radius[sel,None,:]
    vec[:,:,2]*=np.sign(solids.frame[sel,2,2,None])
    box=solids.center[sel,None,:]+np.einsum('ijk,ink->inj',solids.frame[sel],vec)
    return box[:,[[0,1,2],[0,2,3]]].reshape(-1,3,3),np.flatnonzero(sel).repeat(2)

def cells(x,y):return int(math.floor(x/CELL))*65536+int(math.floor(y/CELL))
def assign(tri):
    lo=np.floor((tri[:,:,:2].min(1)-1e-5)/CELL).astype('i8')
    hi=np.floor((tri[:,:,:2].max(1)+1e-5)/CELL).astype('i8')
    width=hi[:,1]+1-lo[:,1]
    n=width*(hi[:,0]+1-lo[:,0])
    if n.max()>5000 or n.sum()>20000000:raise MemoryError('Deck bins')
    j=np.repeat(np.arange(len(tri)),n)
    serial=np.arange(len(j))-(np.cumsum(n)-n)[j]
    bins=(lo[j,0]+serial//width[j])*65536+(lo[j,1]+serial%width[j])
    return bins,j

def collect(drive,top,boxes):
    # Preselect triangles using common tiles and overlapping world bounding boxes.
    key,idx=assign(top)
    order=np.argsort(key);key=key[order];idx=idx[order]
    k,i=assign(drive)
    a=np.searchsorted(key,k)
    n=np.searchsorted(key,k,side='right')-a
    if n.sum()>24000000:raise MemoryError('Deck intersections')
    lo=drive.min(1);hi=drive.max(1);u=top.min(1);v=top.max(1)
    pairs=[]
    for offset in range(0,len(i),65536):
        s=slice(offset,offset+65536)
        j=np.repeat(np.arange(len(i[s])),n[s])
        if not len(j):continue
        row=i[s][j];col=idx[a[s][j]+np.arange(len(j))-(n[s].cumsum()-n[s])[j]]
        margin=np.array([.0001,.0001,.145])
        keep=np.flatnonzero(((lo[row]-v[col])<=margin).all(1)&((u[col]-hi[row])<=margin).all(1))
        if len(keep):pairs.append(row[keep]*len(top)+col[keep])
    unique=np.unique(np.concatenate(pairs))
    return dict(road=drive[unique//len(top)].astype('d'),top=top[unique%len(top)],box=boxes[unique%len(top)])

def bake():
    ROOT.mkdir(exist_ok=True)
    if DATA.exists()or INFO.exists():raise FileExistsError('Keep previous deck index')
    solids=volumes()
    tri=drive_triangles()
    top,boxes=bridge_tops(solids)
    pair=collect(tri,top,boxes)
    np.savez_compressed(DATA,**pair)
    meta=dict(map=REV,source=digest(ROAD),boxes=solids.info['sha256'],pairs=len(pair['road']),
              triangles=len(tri),slabs=int(len(top)//2),matched=int(len(set(pair['box']))),
              bytes=DATA.stat().st_size,sha=digest(DATA))
    write(INFO,meta)
    return meta

def projection(tri):
    a=tri[:,0];b=tri[:,1]-a;c=tri[:,2]-a
    denom=b[:,0]*c[:,1]-b[:,1]*c[:,0]
    if np.min(abs(denom))<1e-8:raise ValueError('Degenerate deck projection')
    return np.column_stack([a,c[:,1]/denom,-c[:,0]/denom,-b[:,1]/denom,b[:,0]/denom,b[:,2],c[:,2]]).tolist()

def height(q,x,y):
    px,py,pz,ux,uy,vx,vy,dz,ez=q
    dx=x-px;dy=y-py
    u=ux*dx+uy*dy
    if u<-.00001 or u>1.00001:return None
    v=vx*dx+vy*dy
    if v<-.00001 or u+v>1.00001:return None
    return pz+u*dz+v*ez

class Deck:
    def __init__(self):
        info=read(INFO)
        if info['map']!=REV or digest(DATA)!=info['sha']or volumes().info['sha256']!=info['boxes'] or digest(ROAD)!=info['source']:
            raise ValueError('Stale deck index')
        with np.load(DATA,allow_pickle=False)as f:
            road=f['road'];top=f['top'];self.ids=f['box']
        r=projection(road);t=projection(top)
        lo=np.maximum(road.min(1),top.min(1))
        hi=np.minimum(road.max(1),top.max(1))
        self.tiles={}
        for i,(p,q)in enumerate(zip(lo,hi)):
            for x in range(math.floor((p[0]-1e-5)/CELL),1+math.floor((q[0]+1e-5)/CELL)):
                for y in range(math.floor((p[1]-1e-5)/CELL),1+math.floor((q[1]+1e-5)/CELL)):
                    self.tiles.setdefault(x*65536+y,[]).append((t[i],r[i],int(self.ids[i])))
        self.info=info

    def verified(self,x,y):
        for slab,road,b in self.tiles.get(cells(x,y),()):
            z=height(slab,x,y)
            if z is None:continue
            u=height(road,x,y)
            if u is not None and abs(z-u)<=.145:
                yield z,b

@lru_cache(maxsize=1)
def deck():return Deck()

class Support:
    def __init__(self,mesh):
        self.base=mesh
        self.extra=deck()
    def levels(self,x,y):
        original=self.base.levels(x,y)
        if cells(x,y)not in self.extra.tiles:return original
        out=list(original)
        for z,b in self.extra.verified(float(x),float(y)):
            if all(abs(h-z)>.08 for h in out):out.append(z)
        return out
    def __getattr__(self,key):return getattr(self.base,key)

if __name__=='__main__':
    if not INFO.exists():print(bake())
    d=deck()
    print('recorded',len(d.tiles),d.info['matched'])
