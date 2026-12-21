"""Tile phase as a bearing and height constraint for alias-prone panoramas.

Fit the texture map on rays intersecting a horizontal plane of unit depth.
Each tile repeats. Enumerate *all* corresponding positions, then use a
separate test of objects above the pavement before considering motion.
"""
from Field.surfaces import *
from scipy.spatial.transform import Rotation
import scan_city as sc
from collections import Counter

def fit(rays,uv):
    if len(rays)<7 or np.max(rays[:,2])>-.18:return
    g=-rays[:,:2]/rays[:,2:3]
    x=np.column_stack([g,np.ones(len(g))])
    if np.linalg.svd(x,compute_uv=False)[-1]<.28:return
    # Search all plausible frequencies of the repeat in two dimensions.
    a=np.linspace(-1.6,1.6,65)
    v=np.stack(np.meshgrid(a,a),2).reshape(-1,2)
    c=np.exp(-2j*np.pi*(g@v.T))
    amounts=np.exp(2j*np.pi*uv).T@c/len(g)
    indices=np.argmax(abs(amounts),axis=1)
    peak=amounts[np.arange(2),indices]
    if np.min(abs(peak))<.56:return
    p=np.vstack([v[indices].T,np.angle(peak)/(2*np.pi)])
    for radius in (.11,.075,.04,.027):
        y=uv+np.rint(x@p-uv)
        e=np.linalg.norm(x@p-y,axis=1)
        ok=e<radius
        if ok.sum()<7 or np.linalg.matrix_rank(x[ok])!=3:return
        p=np.linalg.lstsq(x[ok],y[ok],rcond=None)[0]
    if abs(np.linalg.det(p[:2]))<.01 or ok.mean()<.45:return
    return dict(n=len(rays),support=int(ok.sum()),peak=abs(peak).tolist(),matrix=p[:2].tolist(),
                phase=p[2].tolist(),rms=scale(np.sqrt(np.mean(e[ok]**2))))

def floors(rays,ids,values,materials,uv):
    common=materials[ids[:,0]];pool=(rays[:,2]<-.35)&(values[:,0]>.928)
    for k,n in Counter(common[pool]).most_common(10):
        if n<7:continue
        ok=pool&(common==k)
        f=fit(rays[ok],uv[ids[ok,0],:2])
        if f:yield dict(f,material=int(k))

def walkable_faces(db,model,key):
    blob=db.execute('select glb from model where id=?',(model,)).fetchone()[0]
    rows=list(db.execute('select x,y,z,qx,qy,qz,qw,id from instance where model=?',(model,)))
    for xyz,uv,faces,ref in sc.mesh_primitives(gzip.decompress(blob)):
        if ref!=key:continue
        for x,y,z,*q,instance in rows:
            pts=Rotation.from_quat(q).apply(xyz)[faces]+[x,y,z]
            t=uv[faces].astype('d')
            d=pts[:,1:]-pts[:,:1]
            normal=np.cross(d[:,0],d[:,1])
            ok=(abs(normal[:,2])>.02)&(np.linalg.norm(normal[:,:2],axis=1)<.066*abs(normal[:,2]))
            if ok.any():yield instance,pts[ok],t[ok]

def lattice(pts,t,obs):
    offsets=pts[:,1:]-pts[:,:1]
    rel=t[:,1:]-t[:,:1]
    for tri,d,anchors,m in zip(pts,offsets,t,rel):
        if abs(np.linalg.det(m))<1.e-7:continue
        # The world→UV derivative is inverted to estimate the local→world similarity.
        inv=np.linalg.solve(m,d[:,:2])
        transform=np.asarray(obs['matrix'])@inv
        a,b=np.linalg.svd(transform,compute_uv=False)
        if np.linalg.det(transform)<0. or a/b>1.085 or not 1.05<(a+b)/2<2.6:continue
        yaw=math.atan2(transform[0,1]-transform[1,0],transform[0,0]+transform[1,1])
        height=(a+b)*.5
        phase=np.array(obs['phase'])
        lo=np.ceil(anchors.min(0)-phase-1.e-6).astype(int);hi=np.floor(anchors.max(0)-phase+1.e-6).astype(int)
        if (hi<lo).any()or np.prod(hi-lo+1)>100000:continue
        uv=np.stack(np.meshgrid(*[np.arange(l,h+1)for l,h in zip(lo,hi)]),2).reshape(-1,2)+phase
        bary=(uv-anchors[0])@np.linalg.inv(m)
        valid=(bary.min(1)>=-1.e-6)&(bary.sum(1)<=1.000001)
        for eye in bary[valid]@d+tri[0]:
            yield [*eye[:2],eye[2]+height,yaw,height]

def candidates(observation,index=None,limit=25000):
    index=index or read(LINKS)
    k=observation['material']
    if len(index['models'][k])>200:return {}
    layouts={};n=0
    with closing(scene_db())as db:
        for mid in index['models'][k]:
            for instance,pts,uv in walkable_faces(db,mid,index['keys'][k]):
                points=list(lattice(pts,uv,observation))
                if not points:continue
                n+=len(points)
                if n>limit:return {}
                layouts.setdefault(mid,[]).extend(points)
    return layouts

def diagnostic(name):
    t=time.perf_counter()
    x=np.load(CODES);f=np.load(CACHE/f'materials-{name}.npz')
    for obs in floors(f['rays'],f['ids'],f['values'],x['material'],x['uv']):
        layout=candidates(obs)
        print(name,obs,{k:len(v)for k,v in layout.items()},scale(time.perf_counter()-t),flush=True)
        write(CACHE/f'ground-{name}-{obs["material"]}.json',dict(obs=obs,layout=layout))
if __name__=='__main__':
    for name in sys.argv[1:]or ['R02-10','R02-22','R03-10','R01','R06','R14','R16','R19']:diagnostic(name)
