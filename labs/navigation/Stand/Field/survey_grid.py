"""Fixed, label-free sampling design for an independent map atlas. Read-only source directories."""
from Field import *
from Field.walknet import walking_mesh
from scripts.pilot.world_map_lab.world_navmesh import FLOATS
from scipy.spatial import cKDTree
import ctypes

LOBES=192
BANDS=np.array([.50,.34,.235,.17,.121,.083,.05,.024,.002,-.021,-.054,-.097,-.15,-.232,-.344,-.5],dtype='f')
GRID=CACHE/'station-grid.npz'
TILE=384
SPEC='horizontal-192x16-v1'
PACK=CACHE/'horizon-map.q4'
META=CACHE/'horizon-map.json'
def plan():
    if GRID.exists()or GRID.is_symlink():raise FileExistsError(GRID)
    src=read(WORLD/'stations.json')
    z=np.load(WORLD/'positions.npz');x=z['xyz'][:src['count']]
    c=np.floor(x/[4,4,3]).astype('i4')
    k=(c[:,0]*8192+c[:,1])*1024+c[:,2]
    shift=np.sum((x[:,:2]-c[:,:2]*4-2)**2,axis=1)
    order=np.lexsort((shift,k))
    selected=order[np.r_[True,np.diff(k[order])!=0]]
    dense=x[selected].copy()
    print('dense',len(dense),flush=True)
    lo,hi,bottom,top=map(int,src['bounds'])
    open_space=[]
    with walking_mesh()as nav:
        buf=np.empty(64,'f')
        destination=buf.ctypes.data_as(FLOATS)
        for y in range(bottom+4,top,8):
            for u in range(lo+4,hi,8):
                n=nav.dll.query_levels(nav.handle,u+.125,y+.125,destination,64)
                if n>64:raise RuntimeError('Invalid level count')
                if n<=0:continue
                for level in sorted(set(buf[:n])):
                    if math.isfinite(level):open_space.append((u+.125,y+.125,float(level)))
    coarse=np.asarray(open_space,dtype='f')
    print('visible ground mesh',len(coarse),flush=True)
    dist=cKDTree(dense).query(coarse,distance_upper_bound=3.)[0]
    coarse=coarse[dist>=3.]
    points=np.vstack([dense,coarse]);points[:,2]+=1.55
    if not np.isfinite(points).all():raise ValueError('Bad points')
    if len(points)*LOBES*8>1450*2**20:raise ValueError('Index allocation above budget')
    kind=np.r_[np.ones(len(dense),'u1'),np.zeros(len(coarse),'u1')]
    ix=np.floor(points[:,0]/TILE).astype(int);iy=np.floor(points[:,1]/TILE).astype(int)
    tile=ix*256+iy
    order=np.lexsort((points[:,0],points[:,1],tile))
    keys,starts=np.unique(tile[order],return_index=True)
    bounds=np.c_[ix[order[starts]],iy[order[starts]]]*TILE
    np.savez(GRID,eyes=points[order],kind=kind[order],start=np.r_[starts,len(points)],bounds=bounds,rev=REV,spec=SPEC)
    print('total',len(points),'open',len(coarse),'tiles',len(keys),'MiB',round(len(points)*LOBES*8/2**20,2))
    save('station-plan',dict(map=REV,spec=SPEC,tileSize=TILE,azimuth=LOBES,elevations=BANDS.tolist(),dense=len(dense),
        exterior=len(coarse),stations=len(points),tiles=len(keys),estimatedBytes=len(points)*LOBES*8,grid=digest(GRID)))
if __name__=='__main__':plan()
