"""Directional road paint index. No training routes, camera poses or ground-truth traces.
A narrow reflectance profile is captured once per undirected road sample. Reverse queries flip
both the longitudinal order and the sign of the lateral coordinate.
"""
from Field.paint import *
from scipy.ndimage import uniform_filter1d
from Field.strip import characterize
from Field.arc import Arc
import hashlib

RES=.94
BLOCK=384.
SAMPLE=np.arange(-35,36)*.05
HEADS=np.arange(-2,3,dtype='f')*5.1
CROSS=HEADS[:,None]+SAMPLE[None,:]
STORE=CACHE/'road-paint-v1'
VERSION='line-lobes-v1'
INDEX=STORE/'map.json'
MARGIN=13
WIDTH=len(SAMPLE)-2*MARGIN

def design():
    v,edges,_=read_vehicle_paths()
    with road_nav() as mesh:g=graph(mesh,v,edges)
    links=sorted(set(tuple(sorted((a,b)))for a,b in g.edges))
    first=[];points=[];side=[];metres=0.
    for a,b in links:
        p=np.array(v[a]);q=np.array(v[b]);d=xy(p,q)
        n=max(1,int(round(d/RES)))
        t=(np.arange(n)+.5)/n
        points.append(p[None]+t[:,None]*(q-p)[None])
        side.append(np.broadcast_to([(q[1]-p[1])/d,(p[0]-q[0])/d,0.],(n,3)))
        first.append(n);metres+=d
    xyz=np.vstack(points);vec=np.vstack(side)
    if len(xyz)*5*WIDTH>70*2**20:raise ValueError('Road index over budget')
    # Stable tile IDs, independent of drive direction.
    key=np.floor(xyz[:,:2]/BLOCK).astype('i4')
    tiles,label=np.unique(key,axis=0,return_inverse=True)
    offsets=np.r_[0,np.cumsum(first)]
    idx=np.array([[*a,*b]for a,b in links],dtype='<i4')
    info=dict(revision=REV,spec=VERSION,step=RES,rows=len(xyz),edges=len(links),directed=g.number_of_edges(),
            coverageM=scale(metres),tiles=len(tiles),centres=HEADS.astype(float).round(2).tolist(),
            lateralSamples=WIDTH,sampler=digest(Path(sc.__file__)),builder=digest(Path(__file__)),
            coordinates=hashlib.sha256(xyz.tobytes()+vec.tobytes()+idx.tobytes()+offsets.tobytes()).hexdigest())
    return xyz,vec,tiles,label,idx,offsets,info

def sample(scene,points,normal):
    flat=(points[:,None,None,:]+normal[:,None,None,:]*CROSS[None,:,:,None]+[0.,0.,1.4]).reshape(-1,3).astype('f')
    down=np.zeros_like(flat);down[:,2]=-1.
    rgb,z=scene.sample(flat,down)
    shape=(len(points),len(HEADS),len(SAMPLE))
    a=np.rint(rgb.mean(1)).reshape(shape).astype('f')
    d=z.reshape(shape)
    peak=gaussian_filter1d((a-median_filter(a,(1,1,21))-11).clip(0,100),.9,axis=2)
    peak[(abs(d-d[:,2:3,35:36])>.31)|(d<.1)]=0
    return np.rint(peak[:,:,MARGIN:-MARGIN]*2).astype('u1')

def packet(index):
    path=STORE/f'b{index:04d}.npz'
    if path.resolve()!=path.absolute():raise ValueError('Tile redirect')
    return path

def build():
    if STORE.resolve()!=STORE.absolute()or INDEX.is_symlink():raise RuntimeError('Unexpected directory')
    STORE.mkdir(exist_ok=True)
    xyz,vec,bounds,label,links,start,info=design()
    t=time.perf_counter()
    if not INDEX.exists():
        p=STORE/'roads.npz'
        if any(STORE.iterdir()):raise FileExistsError(STORE)
        np.savez_compressed(p,links=links,start=start)
        write(INDEX,dict(plan=info,roads=digest(p),complete=False,blocks=[]))
    data=read(INDEX)
    if data['plan']!=info or digest(STORE/'roads.npz')!=data['roads']:raise ValueError('Map changed')
    for j,(tx,ty)in enumerate(bounds):
        f=packet(j);ix=np.flatnonzero(label==j)
        if j<len(data['blocks']):
            if digest(f)!=data['blocks'][j]['sha']:raise ValueError('Tile mismatch')
            continue
        if shutil.disk_usage(HOME).free<15*2**30:raise RuntimeError('Free space guard')
        if f.exists():raise FileExistsError(f)
        stamp=time.perf_counter();x=tx*BLOCK;y=ty*BLOCK
        scene=sc.Scene((x-15,x+BLOCK+15,y-15,y+BLOCK+15),REV,texture_limit=1024)
        scores=np.empty((len(ix),len(HEADS),WIDTH),'u1')
        for s in range(0,len(ix),144):
            batch=ix[s:s+144]
            scores[s:s+len(batch)]=sample(scene,xyz[batch],vec[batch])
        del scene
        np.savez_compressed(f,ix=ix.astype('<i4'),power=scores)
        data['blocks'].append(dict(tile=[int(tx),int(ty)],n=len(ix),bytes=f.stat().st_size,
              seconds=scale(time.perf_counter()-stamp),sha=digest(f)))
        write(INDEX,data)
        if j<3 or (j+1)%10==0:print(j+1,len(bounds),sum(v['n']for v in data['blocks']),scale(time.perf_counter()-t),flush=True)
    if sum(v['n']for v in data['blocks'])!=len(xyz):raise ValueError('Missing samples')
    data['complete']=True;write(INDEX,data)
    result=dict(**info,digest=digest(INDEX),bytes=sum(p.stat().st_size for p in STORE.glob('*.npz')),
         seconds=scale(sum(v['seconds']for v in data['blocks'])),rays=int(len(xyz)*CROSS.size))
    save('paint-grid',result);print(result,flush=True)
if __name__=='__main__':build()
