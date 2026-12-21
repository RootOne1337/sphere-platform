"""One bounded resident geometry window for a planned ride. Does not read engine poses."""
from Field import *
from Field.ray_bank import sc

def prepare(route):
    tic=time.perf_counter()
    a=np.asarray([pt for leg in route['legs']for pt in leg['path']],dtype=float)
    lo=a.min(0);hi=a.max(0)
    if not np.isfinite(a).all()or a.shape[1]!=3 or np.prod(hi[:2]-lo[:2]+360.)>1_500_000 or max(hi[:2]-lo[:2])>1520:
        raise ValueError('Route exceeds resident map budget')
    # Scene itself includes the map visibility radius on all sides.
    scene=sc.Scene((lo[0]-19.,hi[0]+19.,lo[1]-19.,hi[1]+19.),REV,texture_limit=256)
    scene.sample(np.asarray([a[0]+[0.,0.,1.5]],dtype='f'),np.array([[0,0,-1]],dtype='f'))
    metrics=dict(prepare=scale(time.perf_counter()-tic),span=(hi-lo).tolist(),
        textures=scene.texels.nbytes,arrays=sum(x.nbytes for x in vars(scene).values()if isinstance(x,np.ndarray)))
    scene.corridor=metrics
    return scene
