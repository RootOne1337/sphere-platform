"""Disposable, bounded geometry cache. Never retain camera output, actor states or itineraries."""
from Field import *
from map_view import sc
from Field.walkgraph import Paths,cKDTree
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components
import hashlib

STORE=CACHE/'sidewalk'
BUDGET=96*2**20
SIDE=128
VERSION='terrain-static-v1'

def safe():
    if STORE.resolve()!=STORE.absolute():raise RuntimeError('Invalid tile root')
    STORE.mkdir(exist_ok=True)
def metrics():
    files=list(STORE.glob('*.npz'))
    return dict(count=len(files),bytes=sum(p.stat().st_size for p in files))
def key(args):
    token=hashlib.sha256(json.dumps([REV,VERSION,*args],separators=(',',':'),allow_nan=False).encode()).hexdigest()
    p=STORE/(token+'.npz')
    if p.resolve()!=p.absolute():raise ValueError('Unsafe tile')
    return p
def put(p,**arrays):
    # Reads still work after exhausting the cache budget. Do not delete unknown records.
    if p.exists():return
    if sum(a.nbytes for a in arrays.values())+metrics()['bytes']>=BUDGET or shutil.disk_usage(HOME).free<15*2**30:return
    q=p.with_suffix('.partial')
    if q.is_symlink():raise RuntimeError('Unsafe staging file')
    with q.open('xb')as f:np.savez_compressed(f,**arrays)
    if metrics()['bytes']+q.stat().st_size>BUDGET:
        q.unlink();return
    q.replace(p)
def network(nav,surface,center):
    safe()
    source=[digest(SOURCE/n)for n in ('walkgraph.py','blocks.py')]
    p=key(['walkable',source,center])
    if not p.exists():
        g=Paths(nav,surface,center)
        put(p,points=g.points,clearance=g.clearance,step=np.array([g.step]),values=g.weights.data,
            cols=g.weights.indices,ptr=g.weights.indptr)
        return g,False
    a=Paths.__new__(Paths);a.center=center
    with np.load(p)as f:
        a.points=f['points'];a.clearance=f['clearance'];a.step=float(f['step'][0])
        n=len(a.points)
        a.weights=csr_matrix((f['values'],f['cols'],f['ptr']),shape=(n,n))
    a.weights.check_format(full_check=True)
    if np.min(a.weights.data)<=0 or not np.isfinite(a.points).all():raise ValueError('Invalid sidewalk cells')
    _,a.labels=connected_components(a.weights,directed=False)
    a.sizes=np.bincount(a.labels);a.nearest=cKDTree(a.points)
    return a,True

class HeightTiles:
    def __init__(self):
        safe()
        self.region=None
        self.scene=None
        self.hits=self.loads=0
        self.layers={}
    def tile(self,i,j,h,step):
        idx=(int(i),int(j),int(h),step)
        if idx in self.layers:return self.layers[idx]
        p=key(['ground',*idx,SIDE,digest(Path(sc.__file__))])
        if p.exists():
            with np.load(p)as f:terrain=f['floor']
            if terrain.shape!=(SIDE,SIDE)or terrain.dtype!='int16':raise ValueError('Invalid elevation')
            self.hits+=1
        else:
            self.loads+=1
            base=np.array([i,j])*SIDE*step
            if self.scene is None or np.max(abs(base-self.region))>68:
                self.region=base
                x,y=base;self.scene=None
                self.scene=sc.Scene((x-69.,x+69.+SIDE*step,y-69.,y+69.+SIDE*step),REV,texture_limit=96)
            yy,xx=np.mgrid[0:SIDE,0:SIDE]
            org=np.c_[base[0]+xx.ravel()*step,base[1]+yy.ravel()*step,np.zeros(SIDE**2)+h*.50+.70].astype('f')
            rays=np.zeros_like(org);rays[:,2]=-1.
            _,depth=self.scene.sample(org,rays)
            terrain=np.where((depth>0)&(depth<2.1),np.rint((.70-depth)*1000),-10000).astype('<i2').reshape(SIDE,SIDE)
            put(p,floor=terrain)
        floor=terrain.astype('f')*.001+h*.50
        self.layers[idx]=floor
        return floor
    def support(self,points,step):
        index=np.rint(points[:,:2]/step).astype('i4')
        if np.max(abs(index*step-points[:,:2]))>1.e-5:raise ValueError('Queries must lie on the pixel grid')
        where=np.c_[index//SIDE,np.rint(points[:,2]*2).astype('i4')]
        tiles,keys=np.unique(where,axis=0,return_inverse=True)
        out=np.zeros(len(points),'f')
        for q,(i,j,h)in enumerate(tiles):
            selected=keys==q
            u,v=(index[selected]%SIDE).T
            out[selected]=self.tile(i,j,h,step)[v,u]
        return out
