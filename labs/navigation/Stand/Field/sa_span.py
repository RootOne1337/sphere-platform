"""Measure bridge transitions and expansion joints beside surveyed deck slabs.

Every extra height has two sources, one structural and one visual.
A joint additionally requires a continuous road no more than 1.35 m to each side.
"""
from Field.sa_decks import ROAD,CACHE,REV,deck,volumes,projection,height,cells,assign,bridge_tops,collect,CELL
from Field import read,write,digest,scale
from functools import lru_cache
import numpy as np
import struct,math,gzip
from contextlib import closing
from scipy.spatial.transform import Rotation

JOINT='25416fe9e768e42b297577cc5071199b2e74fdf9ec4ab7d83e2150dae22a8bee'
ROOT=CACHE/'deck-v2'
DATA=ROOT/'links.npz'
INFO=ROOT/'links.json'

def filter_faces(raw):
    cross=np.cross(raw[:,1]-raw[:,0],raw[:,2]-raw[:,0])
    z=abs(cross[:,2])
    return raw[(z>.002)&(np.linalg.norm(cross[:,:2],axis=1)<.27*z)]

def nearby(tiles):
    # Limit supplementary triangles to the neighbourhood of a previously verified deck.
    from scipy.spatial import cKDTree
    keys=np.array(sorted(tiles))
    a=(keys+32768)//65536
    cells_xy=np.c_[a,keys-a*65536]
    tree=cKDTree((cells_xy+.5)*CELL)
    groups={0:[],3:[]}
    fmt=struct.Struct('<II4f')
    with ROAD.open('rb') as f:
        if f.read(8)!=b'BRGEO1\0\0':raise ValueError('Geometry header')
        while b:=f.read(24):
            kind,n,x0,y0,x1,y1=fmt.unpack(b)
            if n>1000000 or not n:raise ValueError('Geometry count')
            if kind not in groups or not tree.query_ball_point([.5*(x0+x1),.5*(y0+y1)],.5*math.hypot(x1-x0,y1-y0)+CELL):
                f.seek(n*36,1)
                continue
            raw=np.frombuffer(f.read(n*36),'<f4').reshape(n,3,3)
            groups[kind].append(filter_faces(raw))
        if f.tell()!=ROAD.stat().st_size:raise ValueError('Geometry length')
    def limit(tri):
        bins,j=assign(tri)
        return tri[np.unique(j[np.isin(bins,keys)])].astype('d')
    return limit(np.vstack(groups[0])),limit(np.vstack(groups[3]))

def joints(ids,world):
    from Field.sa_instance import scene_db
    from Field.sa_resident import sc
    by_instance={}
    for i in np.unique(ids):
        entry=world.lookup[world.source[i]][1]
        by_instance.setdefault(entry,set()).add(int(i))
    top,ix=bridge_tops(world)
    rows=[]
    with closing(scene_db())as db:
        for i,boxes in by_instance.items():
            src=db.execute('SELECT m.glb,i.x,i.y,i.z,i.qx,i.qy,i.qz,i.qw FROM instance i JOIN model m ON i.model=m.id WHERE i.id=?',(i,)).fetchone()
            frame=Rotation.from_quat(src[4:]).as_matrix()
            for xyz,uv,faces,key in sc.mesh_primitives(gzip.decompress(src[0])):
                if key!=JOINT:continue
                q=filter_faces((xyz@frame.T+np.asarray(src[1:4]))[faces])
                if not len(q):continue
                for box in sorted(boxes):
                    for plane in top[ix==box]:
                        use=((q.min(1)-plane.max(0))<.08).all(1)&((plane.min(0)-q.max(1))<.08).all(1)
                        for tri in q[use]:rows.append((box,plane,tri))
    if not rows:raise ValueError('No verified expansion joints')
    a,b,c=zip(*rows)
    return dict(jbox=np.array(a),slab=np.stack(b),joint=np.stack(c))

def bake():
    ROOT.mkdir(exist_ok=True)
    if DATA.exists()or INFO.exists():raise FileExistsError('Keep previous bridge survey')
    base=deck()
    coords={t+x*65536+y for t in base.tiles for x in (-1,0,1)for y in (-1,0,1)}
    solid,drive=nearby(coords)
    print('surrounding',len(coords),len(solid),len(drive),flush=True)
    group=collect(drive,solid,np.arange(len(solid)))
    joint=joints(base.ids,volumes())
    np.savez_compressed(DATA,road=group['road'],physical=group['top'],**joint)
    info=dict(map=REV,deck=base.info['sha'],world=base.info['source'],joint=JOINT,
        sourceTiles=len(coords),roads=len(drive),physical=len(solid),links=len(group['road']),
        jointPairs=len(joint['joint']),boxes=len(np.unique(joint['jbox'])),data=digest(DATA),size=DATA.stat().st_size)
    write(INFO,info)
    return info

def group_by_tile(a,b,k):
    lo=np.maximum(a.min(1),b.min(1))
    hi=np.minimum(a.max(1),b.max(1))
    keep=((lo[:,:2]-hi[:,:2])<1.e-5).all(1)
    j=np.flatnonzero(keep);at=projection(a[j]);bt=projection(b[j])
    grid={}
    for i,x,y in zip(j,at,bt):
        for u in range(math.floor((lo[i,0]-1.e-5)/CELL),1+math.floor((hi[i,0]+1.e-5)/CELL)):
            for v in range(math.floor((lo[i,1]-1.e-5)/CELL),1+math.floor((hi[i,1]+1.e-5)/CELL)):
                grid.setdefault(u*65536+v,[]).append((x,y,int(k[i])))
    return grid

class Span:
    def __init__(self):
        self.base=deck()
        info=read(INFO)
        if (info['map']!=REV or info['world']!=self.base.info['source']or info['deck']!=self.base.info['sha']
            or info['joint']!=JOINT or info['data']!=digest(DATA)):raise ValueError('Stale bridge survey')
        with np.load(DATA,allow_pickle=False)as f:
            self.surface=group_by_tile(f['physical'],f['road'],np.arange(len(f['road'])))
            self.seam=group_by_tile(f['slab'],f['joint'],f['jbox'])
        self.tiles=set(self.surface)|set(self.seam)|set(self.base.tiles)
        self.info=info

    def plain(self,x,y):
        yield from ((a,'slab',k)for a,k in self.base.verified(x,y))
        for solid,road,k in self.surface.get(cells(x,y),()):
            z=height(solid,x,y)
            if z is None:continue
            u=height(road,x,y)
            if u is not None and abs(z-u)<=.145:yield z,'mesh',k

    def verified(self,x,y):
        yield from self.plain(x,y)
        for slab,joint,k in self.seam.get(cells(x,y),()):
            z=height(slab,x,y)
            if z is None:continue
            u=height(joint,x,y)
            if u is None or abs(z-u)>.08:continue
            # The actual deck plane, joint texture and both support samples must agree.
            for vec in volumes().frame[k,:2,:2].T:
                if all(any(abs(a-z)<.15 for a,_,_ in self.plain(x+d*vec[0],y+d*vec[1]))for d in (-1.35,1.35)):
                    yield z,'joint',k
                    break

@lru_cache(maxsize=1)
def span():return Span()

class Surface:
    def __init__(self,mesh):
        self.base=mesh
        self.extra=span()
    def levels(self,x,y):
        heights=self.base.levels(x,y)
        if cells(x,y)not in self.extra.tiles:return heights
        z=list(heights)
        for h,_,_ in self.extra.verified(float(x),float(y)):
            if all(abs(h-v)>.08 for v in z):z.append(h)
        return z
    def __getattr__(self,key):return getattr(self.base,key)
    def supported_batch(self,points):
        from Field.sa_checks import Network
        if type(self.base)is Network:
            from Field.sa_span_batch import supported
            return supported(self,points)
        return self.reference_batch(points)
    def reference_batch(self,points):
        from Field.sa_checks import supported
        from Field.lanes import level
        proof=supported(self.base,points)
        # A deck can only add levels. Preserve the same near-level merge rule for
        # every failure in the base map, including a bridge above another road.
        for i in np.flatnonzero(~proof):
            proof[i]=level(self,points[i])is not None
        return proof

if __name__=='__main__':
    if not INFO.exists():print(bake())
    d=span()
    print('indexed',len(d.tiles),len(d.seam))
