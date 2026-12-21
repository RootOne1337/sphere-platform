"""Survey urban districts by material continuity instead of reusing demonstrated itineraries."""
from Field.material import *
from collections import defaultdict
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

def dense_sites(surface):
    # Group sidewalks and plaza triangles by 200 m block and by approximate elevation.
    votes=defaultdict(float)
    for offset,n,kind,bottom,top in surface.chunks:
        if kind not in (4,5):continue
        tri=np.ndarray((n,3,3),'<f4',surface.data,offset)
        coords=tri.mean(1)
        v=tri[:,1:,:2]-tri[:,:1,:2];area=abs(v[:,0,0]*v[:,1,1]-v[:,0,1]*v[:,1,0])*.5
        pts=np.floor(coords/[200,200,8]).astype(int)
        for q,a in zip(pts,area):
            if a>0:votes[tuple(q)]+=float(a)
    out=[]
    for p,w in sorted(votes.items(),key=lambda x:-x[1]):
        val=(np.array(p)+.5)*[200,200,8]
        if all(xy(val,o)>475 for o in out):out.append(val)
        if len(out)==42:break
    return out

def raster(surface,center,extent,step,margin=6.9):
    lo=np.array(center)-[extent,extent,margin]
    hi=np.array(center)+[extent,extent,margin]
    foot,road,_=source_masks(surface,[*lo,*hi],spacing=step)
    clear=cv2.distanceTransform((foot&~road).astype('u1'),cv2.DIST_L2,5)*step
    return clear,lo,road

def components(clear,radius):
    n,labels,st,cent=cv2.connectedComponentsWithStats((clear>=radius).astype('u1'),connectivity=4)
    for j in np.argsort(-st[1:,4])[:12]+1:
        if st[j,4]<100:break
        yield j,labels,st[j]

def survey():
    report=[]
    with walking_mesh()as nav,pavement(nav)as surface:
        for i,p in enumerate(dense_sites(surface)):
            step=.65
            clear,lo,_=raster(surface,p,540.,step)
            found=list(components(clear,.75))
            size=max([np.linalg.norm(r[2:4])*step for _,l,r in found]or [0])
            metric=max([int(r[4])for _,l,r in found]or [0])
            report.append(dict(id=i,center=p.tolist(),span=scale(size),open=metric))
            print(i,tuple(int(v)for v in p),round(size),metric,flush=True)
            del found
    write(CACHE/'blocks.json',report)
if __name__=='__main__':survey()
