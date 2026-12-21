"""Vote over independent retrieval channels and search for the viewpoint along road and facade axes."""
from Field.sa_focus import *
from Field.periods import direction

def consensus(source):
 keys=('qlum','qsky','hlum','hsky','hedges','nlow','htint','nedges','structure','outline','facade','slope','contrast','combined','color','global','iter3')
 arrays=[source[k][:60,:6]for k in keys]
 pts=np.vstack(arrays)
 group=np.repeat(np.arange(len(arrays)),[len(a)for a in arrays])
 weight=np.concatenate([1./(1+np.arange(len(a))*.2)**.78 for a in arrays])
 meta=np.c_[pts[:,:3],np.cos(pts[:,3])*80,np.sin(pts[:,3])*80]
 from scipy.spatial import cKDTree
 mat=cKDTree(meta)
 index=mat.sparse_distance_matrix(mat,19.,output_type='coo_matrix')
 value=np.zeros((len(pts),len(arrays)),'f')
 np.maximum.at(value,(index.row,group[index.col]),weight[index.col]*np.exp(-.0029*index.data**2))
 total=value.sum(1)
 order=np.argsort(-total)
 return pts[order],total[order],group[order]

def principal(point,candidates):
    ref=point[:3];group=candidates[:750,:3]
    local=group[np.linalg.norm(group-ref,axis=1)<17]
    if len(local)>=6:
        val,vec=np.linalg.eigh(np.cov(local[:,:2].T))
        if val[1]>1.8*val[0]and val[1]>4.:return vec[:,1]
    d=direction(point[:3])
    return np.array([1.,0.]) if d is None else d[:2]

def wide_strip(scene,sw,point,near):
    axis=principal(point,near)
    side=np.array([-axis[1],axis[0]])
    a,b=np.meshgrid(np.arange(-17,18,dtype='f')*.60,np.arange(-3,4,dtype='f')*.55)
    delta=a.reshape(-1,1)*axis+b.reshape(-1,1)*side
    q=plane(scene,grid(point[None,:],delta))
    return q

def tighten(scene,sw,src,rows):
    # Combine multiple hypotheses along a road with fine searches around independently
    # supported high-resolution candidates. Do not select by colour similarity alone.
    pts=spaced(rows,10,radius=.68,deg=4.)
    delta=ring(.296,True)
    options=plane(scene,grid(pts,delta))
    candidates=np.vstack([pts,options])
    v,ev,_=order_set(scene,sw,candidates,336,FINE,2)
    return spaced(v,8,.78)

def shortlist(scene,sw,src,anchor):
    v,s,g=consensus(src)
    if anchor is None:anchor=v[0]
    group=v[(np.linalg.norm(v[:,:3]-anchor[:3],axis=1)<14.)&
            (abs((v[:,3]-anchor[3]+math.pi)%math.tau-math.pi)<.16)]
    pts=np.vstack([anchor[None,:],group[:60,:6],wide_strip(scene,sw,anchor,v)])
    a,e,_=order_set(scene,sw,pts,184,LAT,2)
    return tighten(scene,sw,src,a)

def trial(scene,name,run):
    p=cache('p2',name)
    if not p.exists():return
    f=cache(run,name)
    if not f.with_suffix('.json').exists():
        sw,_=raw_sweep(*packet(name),1)
        with np.load(cache('p1',name),allow_pickle=False)as data:
            src=dict(data)
        sets=[]
        v,s,_=consensus(src)
        with np.load(p)as a:global_set=a['values']
        centres=spaced(np.vstack([v[0],global_set[:45],v[1:12]]),4,14,14.)
        for c in centres[:3]:
            tic=time.perf_counter()
            results=shortlist(scene,sw,src,c)
            sets.append(dict(anchor=c.tolist(),r=results.tolist(),seconds=scale(time.perf_counter()-tic)))
        write(f.with_suffix('.json'),sets)
    results=read(f.with_suffix('.json'))
    q=next(p for p in read(NATIVE/f'{name}-truth.json')['skeleton']if p[0]>=0)
    out=[]
    for group in results:
        rows=np.array(group['r'])
        a=abs((rows[:,3]-q[9]+math.pi)%math.tau-math.pi)
        d=np.linalg.norm(rows[:,:3]-q[13:16],axis=1)
        hit=(d<1.38)&(a<.065)
        out.append([round(group['seconds'],2),round(d[0],2),round(math.degrees(a[0]),2),round(rows[0,4],3),int(np.argmax(hit)) if hit.any()else None])
    print(name,out,flush=True)
if __name__=='__main__':
    with closing(WorldRays())as world:
        for key in sys.argv[2:]:trial(world,key,sys.argv[1])
