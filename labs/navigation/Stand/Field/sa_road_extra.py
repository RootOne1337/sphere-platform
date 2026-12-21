"""Second pass at physical lane support on the full directed vehicle graph.
A candidate is an option for planning. It cannot certify clearance at a junction.
"""
from Field.road_marks import PaintMap
from Field.paint_grid import RES,BLOCK,WIDTH,sample,sc,INDEX
from Field.lanes import read_vehicle_paths,level,road_nav,graph
from Field import *
import hashlib

STORE2=CACHE/'road-paint-links-v2'
INDEX2=STORE2/'map.json'
EXTRA=STORE2/'links.npz'
WIDTHS=(2.48,1.92,1.45,3.35,4.3,5.75,7.65)
def examine(mesh):
    v,e,meta=read_vehicle_paths()
    original=set(graph(mesh,v,e).edges)
    additions=[]
    for (a,b),q in e.items():
        if (a,b)in original or not q.forward or abs(v[a][2]-v[b][2])>=q.distance*.25:continue
        u,w,t=v[a];dx,dy=q.direction
        n=math.ceil(q.distance/2.5)
        vec=(v[b][2]-t)/n
        widths=[]
        for val in WIDTHS:
            def prob(j):
                d=q.distance*(j+.5)/n
                return level(mesh,(u+dx*d+val*dy,w+dy*d-val*dx,t+vec*(j+.5)))is not None
            if not prob(n//2):continue
            if all(prob(j)for j in range(n)):widths.append(val)
        if widths:additions.append((a,b,widths))
    return v,original,additions,meta

def measure():
    with road_nav()as mesh:v,regular,additional,meta=examine(mesh)
    have=set(tuple(sorted(k))for k in regular)
    missing=sorted(set(tuple(sorted((a,b)))for a,b,_ in additional)-have)
    first=[];points=[];side=[];metres=0.
    for a,b in missing:
        p=np.array(v[a]);q=np.array(v[b]);d=xy(p,q)
        n=max(1,int(round(d/RES)))
        t=(np.arange(n)+.5)/n
        points.append(p[None]+t[:,None]*(q-p)[None])
        side.append(np.tile([(q[1]-p[1])/d,-(q[0]-p[0])/d,0.],(n,1)))
        first.append(n);metres+=d
    xyz=np.vstack(points);vec=np.vstack(side)
    if len(xyz)*5*WIDTH>64*2**20:raise ValueError('Supplement too large')
    tiles,label=np.unique(np.floor(xyz[:,:2]/BLOCK).astype('i4'),axis=0,return_inverse=True)
    offsets=np.r_[0,np.cumsum(first)]
    idx=np.array([[*a,*b]for a,b in missing],dtype='<i4')
    directed=np.array([[*a,*b]for a,b,_ in additional],'<i4')
    options=np.array([[w in widths for w in WIDTHS]for a,b,widths in additional],'u1')
    sha=hashlib.sha256()
    for x in (idx,offsets,directed,options,xyz,vec):sha.update(x.tobytes())
    stamp=dict(map=REV,sources={str(k):v for k,v in meta['files'].items()},graph=digest(INDEX),program=digest(Path(__file__)),
               shader=digest(Path(sc.__file__)),step=RES,rows=len(xyz),extra=len(additional),
               links=len(missing),total=len(regular)+len(additional),length=scale(metres),identity=sha.hexdigest())
    if STORE2.is_symlink()or STORE2.resolve()!=STORE2.absolute():raise RuntimeError('Unexpected index path')
    STORE2.mkdir(exist_ok=True)
    if not INDEX2.exists():
        if EXTRA.exists():raise FileExistsError(EXTRA)
        np.savez(EXTRA,links=idx,start=offsets,directed=directed,options=options)
        write(INDEX2,dict(plan=stamp,source=digest(EXTRA),blocks=[],complete=False))
    data=read(INDEX2)
    if data['plan']!=stamp or data['source']!=digest(EXTRA):raise ValueError('Stale plan')
    print('start',len(missing),len(xyz),len(tiles),flush=True)
    for j,(tx,ty)in enumerate(tiles):
        path=STORE2/f'block-{j:04d}.npz'
        if j<len(data['blocks']):
            if digest(path)!=data['blocks'][j]['sha']:raise ValueError('Road tile mismatch')
            continue
        if path.exists():raise FileExistsError(path)
        tic=time.perf_counter();x=tx*BLOCK;y=ty*BLOCK
        scene=sc.Scene((x-15,x+BLOCK+15,y-15,y+BLOCK+15),REV,texture_limit=1024)
        ix=np.flatnonzero(label==j)
        scores=np.empty((len(ix),5,WIDTH),'u1')
        for s in range(0,len(ix),144):
            batch=ix[s:s+144]
            scores[s:s+len(batch)]=sample(scene,xyz[batch],vec[batch])
        del scene
        np.savez_compressed(path,ix=ix.astype('<i4'),power=scores)
        data['blocks'].append(dict(n=len(ix),seconds=scale(time.perf_counter()-tic),sha=digest(path)))
        write(INDEX2,data)
        if (j+1)%10==0:print('tile',j+1,len(tiles),flush=True)
    if sum(t['n']for t in data['blocks'])!=len(xyz):raise ValueError('Incomplete survey')
    data['complete']=True;write(INDEX2,data)
    result={k:v for k,v in stamp.items()if k!='sources'}
    result.update(seconds=scale(sum(row['seconds']for row in data['blocks'])),bytes=sum(f.stat().st_size for f in STORE2.glob('*.npz')))
    save('sa-road-extra',result)
    print('complete',result['extra'],result['length'],result['bytes'],flush=True)
if __name__=='__main__':measure()
