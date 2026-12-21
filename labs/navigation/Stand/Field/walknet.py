"""Select independent, connected trials on the walking mesh and screen collision support."""
from Field import *
from scripts.pilot.world_map_lab.serve_world_navmesh import Network,pedestrian_release,movement_step
from scripts.pilot.world_map_lab.source_pavement_support import MeshSupportedFootSurface
from scripts.pilot.world_map_lab.pedestrian_clearance import continuous_floor,continuous_pavement
from types import SimpleNamespace
from contextlib import contextmanager
import sqlite3
from scipy.spatial import cKDTree
from scipy import ndimage
import collections

@contextmanager
def walking_mesh():
    with Network(pedestrian_release(NET),'walk') as nav:
        if nav.meta['placementRevision']!=REV:raise ValueError('Different map')
        yield nav

@contextmanager
def pavement(nav):
    surface=MeshSupportedFootSurface(NET,SimpleNamespace(meta=nav.meta),pavement=True,
                          check_visibility=False,material_overlay=REF/'junction-walkways-v1.bin')
    surface.bind(nav)
    try:yield surface
    finally:surface.close()

def landmarks():
    """Centers of tall objects with a sufficiently wide footprint, not a city classification."""
    with sqlite3.connect((NET/'detail-scene.sqlite').as_uri()+'?mode=ro&immutable=1',uri=True) as db:
        return cKDTree(db.execute('select (minx+maxx)*.5,(miny+maxy)*.5 from spatial where maxz-minz>5 and maxx-minx>5 and maxy-miny>5 and maxx-minx<90 and maxy-miny<90').fetchall())

def communities():
    data=np.load(WORLD/'stations.npz')
    q=data['xyz'][data['modes']==2]
    grid=np.zeros((6656,6144),np.uint8)
    i=(q[:,:2]+3072).astype(int);grid[i[:,1],i[:,0]]=1
    r,n=ndimage.label(grid,np.ones((3,3)));idx=r[i[:,1],i[:,0]]
    regions=ndimage.find_objects(r)
    for k in sorted(range(n),key=lambda j:-sum((s.stop-s.start)**2 for s in regions[j]))[:38]:
        cells=q[idx==k+1]
        yield k+1,cells

def support(surface,path,spacing=2):
    counter=collections.Counter()
    for a,b in zip(path,path[1:]):
        n=max(1,int(math.dist(a,b)/spacing)+1)
        for i in range(n):
            x=[u+(v-u)*i/n for u,v in zip(a,b)];y=[u+(v-u)*(i+1)/n for u,v in zip(a,b)]
            row=surface._measure(x,y,samples=6)
            if row['bodyIntersections']:counter['blocked']+=1
            if continuous_pavement(row):counter['paved']+=1
            elif continuous_floor(row):counter['other']+=1
            else:counter['unconfirmed']+=1
    return dict(counter)

def survey():
    rng=np.random.default_rng(20261220)
    trees=landmarks()
    with walking_mesh() as nav,pavement(nav) as foot:
        print('mesh',nav.meta.get('cell'),nav.meta.get('maxClimb'),flush=True)
        data=[]
        for k,positions in communities():
            p=positions[rng.integers(len(positions))]
            for _ in range(3):
                distances=np.linalg.norm(positions[:,:2]-p[:2],axis=1)
                a=p;p=positions[np.argmax(distances)]
            best=None
            for cut in (1,0):
                r=nav.route(a,p,pavement=bool(cut))
                if r['status']=='complete' and r['length']<2.8*xy(a,p):
                    best=r;break
            if not best:continue
            path=r['path']
            density=trees.query_ball_point(np.array(path)[:,:2],65.,return_length=True)
            quality=support(foot,path,spacing=3.0)
            item=dict(cluster=k,a=a.tolist(),b=p.tolist(),length=round(r['length'],1),waypoints=len(path),paved=bool(cut),
                      density=round(float(np.median(density)),2),samples=quality)
            print(k,item['a'][:2],item['b'][:2],item['length'],cut,item['density'],quality,flush=True)
            data.append(item)
            write(CACHE/'walk-candidates.json',data)
if __name__=='__main__':survey()
