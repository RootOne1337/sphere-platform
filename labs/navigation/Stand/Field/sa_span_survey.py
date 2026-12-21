"""Directional road paint supplement on edges with new deck support only."""
from Field.sa_road_extra import *
from Field.sa_connectors import Expanded
from Field.sa_span import Surface,span,cells,INFO,CELL
import psutil

DIR=CACHE/'road-paint-links-v3'
LINKS=DIR/'links.npz'
STAMP=DIR/'map.json'

def inspect_links(mesh):
    world=Surface(mesh)
    v,e,meta=read_vehicle_paths()
    paint=Expanded(meta)
    known=set(graph(mesh,v,e).edges)|set(paint.additional)
    extra=[]
    for (a,b),q in e.items():
        if (a,b)in known or not q.forward or abs(v[a][2]-v[b][2])>=q.distance*.25:continue
        point=np.array(v[a],'d')
        vec=np.array(v[b],'d')-point
        right=np.array([q.direction[1],-q.direction[0],0.])
        n=math.ceil(q.distance)
        axis=point[None]+vec[None]*((np.arange(n)+.5)/n)[:,None]
        # At least one real query point on the edge must acquire new support.
        widths=[]
        for w in WIDTHS:
            p=axis+w*right
            if not any(cells(x,y)in world.extra.tiles for x,y in p[::5,:2]):continue
            if level(world,p[n//2])is None:continue
            if all(level(world,r)is not None for r in p)and any(level(mesh,r)is None for r in p):
                widths.append(w)
        if widths:extra.append((a,b,widths))
    missing=sorted(set(tuple(sorted((a,b)))for a,b,_ in extra if (*min(a,b),*max(a,b))not in paint.ids))
    return v,extra,missing,paint.identity

def survey():
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    if DIR.is_symlink()or DIR.resolve()!=DIR.absolute():raise RuntimeError('Unexpected index path')
    DIR.mkdir(exist_ok=True)
    with road_nav()as mesh:v,extra,missing,base=inspect_links(mesh)
    print('directed',len(extra),'new segments',len(missing),flush=True)
    first=[];points=[];side=[];metres=0.
    for a,b in missing:
        p=np.array(v[a]);q=np.array(v[b]);d=xy(p,q)
        n=max(1,int(round(d/RES)))
        t=(np.arange(n)+.5)/n
        points.append(p[None]+t[:,None]*(q-p)[None])
        side.append(np.tile([(q[1]-p[1])/d,(p[0]-q[0])/d,0.],(n,1)))
        first.append(n);metres+=d
    xyz=np.vstack(points);vec=np.vstack(side)
    if len(xyz)*5*WIDTH>12*2**20:raise ValueError('Supplement too large')
    tiles,label=np.unique(np.floor(xyz[:,:2]/BLOCK).astype('i4'),axis=0,return_inverse=True)
    offsets=np.r_[0,np.cumsum(first)]
    idx=np.array([[*a,*b]for a,b in missing],dtype='<i4')
    directed=np.array([[*a,*b]for a,b,_ in extra],'<i4')
    options=np.array([[w in widths for w in WIDTHS]for a,b,widths in extra],'u1')
    sha=hashlib.sha256()
    for x in (idx,offsets,directed,options,xyz,vec):sha.update(x.tobytes())
    stamp=dict(map=REV,previous=base,bridge=digest(INFO),program=digest(Path(__file__)),
               shader=digest(Path(sc.__file__)),step=RES,rows=len(xyz),extra=len(extra),tileCount=len(tiles),
               links=len(missing),length=scale(metres),identity=sha.hexdigest())
    if not STAMP.exists():
        if LINKS.exists():raise FileExistsError(LINKS)
        np.savez(LINKS,links=idx,start=offsets,directed=directed,options=options)
        write(STAMP,dict(plan=stamp,source=digest(LINKS),blocks=[],complete=False))
    data=read(STAMP)
    if data['plan']!=stamp or data['source']!=digest(LINKS):raise ValueError('Stale plan')
    print('start',len(missing),len(xyz),len(tiles),flush=True)
    for j,(tx,ty)in enumerate(tiles):
        path=DIR/f'block-{j:04d}.npz'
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
        write(STAMP,data)
        print('tile',j+1,len(tiles),flush=True)
    if sum(t['n']for t in data['blocks'])!=len(xyz):raise ValueError('Incomplete survey')
    data['complete']=True;write(STAMP,data)
    result=dict(stamp)
    result.update(seconds=scale(sum(row['seconds']for row in data['blocks'])),bytes=sum(f.stat().st_size for f in DIR.glob('*.npz')))
    save('sa-span-survey',result)
    print('complete',result['extra'],result['length'],result['bytes'],flush=True)
if __name__=='__main__':survey()
