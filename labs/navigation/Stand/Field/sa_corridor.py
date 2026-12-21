"""One bounded resident geometry window for a planned ride. Does not read engine poses."""
from Field import *
from Field.sa_texels import Quick

def prepare(route):
    tic=time.perf_counter()
    a=np.asarray([pt for leg in route['legs']for pt in leg['path']],dtype=float)
    lo=a.min(0);hi=a.max(0)
    if not np.isfinite(a).all()or a.shape[1]!=3 or np.prod(hi[:2]-lo[:2]+360.)>1_500_000 or max(hi[:2]-lo[:2])>1520:
        raise ValueError('Route exceeds resident map budget')
    # Scene itself includes the map visibility radius on all sides.
    scene=Quick((lo[0]-19.,hi[0]+19.,lo[1]-19.,hi[1]+19.),REV,texture_limit=256)
    scene.sample(np.asarray([a[0]+[0.,0.,1.5]],dtype='f'),np.array([[0,0,-1]],dtype='f'))
    metrics=dict(prepare=scale(time.perf_counter()-tic),span=(hi-lo).tolist(),
        textures=scene.texels.nbytes,arrays=sum(x.nbytes for x in vars(scene).values()if isinstance(x,np.ndarray)))
    scene.corridor=metrics
    return scene

def ahead(roads,inventory,goals):
    # This optional prefetch knows the public vehicle inventory and the requested stops only.
    from Field.sa_dispatch import on_road,stops
    choices=[]
    for road in roads.values():
        for point in inventory:
            try:
                _,start,offset=on_road(road,point)
                if not .65<=offset<1.95:continue
                _,end=stops(road,goals[:-1],start,goals[-1])
            except ValueError:continue
            pts=[road.at(s)for s in np.linspace(start,end,max(3,math.ceil((end-start)/6.)))]
            pts.extend((point,goals[-1]))
            choices.append(pts)
    if len(choices)!=1:return None
    xyz=np.asarray(choices[0])
    try:out=prepare({'legs':[{'path':choices[0]}]})
    except ValueError:return None
    return xyz.min(0)[:2]-18.,xyz.max(0)[:2]+18.,out

def select(pending,route):
    tic=time.perf_counter()
    if pending is not None:
        preload=pending.result()
        if preload is not None:
            lo,hi,window=preload
            pts=np.array([p[:2]for leg in route['legs']for p in leg['path']])
            if (pts>=lo).all()and(pts<=hi).all():
                window.corridor.update(prefetched=True,wait=scale(time.perf_counter()-tic))
                return window
    window=prepare(route)
    window.corridor.update(prefetched=False,wait=scale(time.perf_counter()-tic))
    return window
