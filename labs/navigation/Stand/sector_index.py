"""Rebuild street landmarks from offline geometry. This module has no query or pose inputs."""
from paths_mobile import *
sys.path.insert(0,str(BASE/'Tracking'))
from map_view import sc,REV,np,cv2,math
from scripts.pilot.world_map_lab.source_block_locator import rootsift,SourceBlockLocator
from concurrent.futures import ProcessPoolExecutor
import shutil
CENTERS=[(512,704),(-2240,-256),(-2752,1088),(-384,2560),(-1792,-2624),(-2944,2560),(2624,-2432),(-2752,1728),(-2304,1344),(2496,-2304)]
RINGS=Path('D:/SphereRouteLabArtifacts/2026-11-27-world-metre-atlas/feature-v4/rings')
INDEX=TEMP/'coverage-index'
OLD=REF/'eleven-cells'
def sites(c):
 meta=read(RINGS/'index.json')
 assert meta['revision']==REV
 e=np.load(RINGS/'eyes.npy',mmap_mode='r')[meta['drive']:]
 e=e[np.max(abs(e[:,:2]-c),axis=1)<=80]
 grid=np.floor(e[:,:2]/16)
 err=np.linalg.norm(e[:,:2]-(grid+.5)*16,axis=1)
 ix=np.argsort(err,kind='stable')
 return e[ix[np.unique(grid[ix],axis=0,return_index=True)[1]],:3]
def tile(c):
 cv2.setNumThreads(1)
 out=TEMP/('block-%d-%d.npz'%c)
 if out.exists():return out
 x,y=c
 eyes=sites(c)
 print(c,len(eyes),flush=True)
 if not len(eyes):raise ValueError(c)
 mesh=sc.Scene((x-80,x+80,y-80,y+80),REV,texture_limit=384)
 det=cv2.SIFT_create(nfeatures=640,contrastThreshold=.012)
 ds=[];pts=[];n=[]
 for eye in eyes:
  count=0
  for a in range(4):
   rgb,depth,rays=mesh.view(eye.astype(float),a*math.pi/2,-.04,w=448,h=252,focal=201*448/640)
   k,d=det.detectAndCompute(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),None)
   if d is None:continue
   u,v=np.rint([p.pt for p in k]).astype(int).T
   u=u.clip(0,447);v=v.clip(0,251)
   dist=depth[v,u];good=(dist>1.4)&(dist<130)
   pts.append((eye+rays[v[good],u[good]]*dist[good,None]).astype('f'))
   ds.append(d[good].astype('u1'));count+=int(good.sum())
  n.append(count)
 np.savez(out.with_suffix('.stage.npz'),desc=np.concatenate(ds),xyz=np.concatenate(pts),counts=n,cameras=eyes.astype('f'))
 out.with_suffix('.stage.npz').replace(out)
 print('Built',c,sum(n),flush=True)
 return out
def build():
 if shutil.disk_usage(HOME).free<17*2**30:raise RuntimeError('Free space guard')
 if (INDEX/'index.json').exists():raise FileExistsError(INDEX)
 INDEX.mkdir(exist_ok=True)
 with ProcessPoolExecutor(2) as pool:files=list(pool.map(tile,CENTERS))
 for name in ('axes.npy','mean.npy','instances.npz'):shutil.copyfile(OLD/name,INDEX/name)
 def join(k):
  values=[]
  for fn in files:
   with np.load(fn,allow_pickle=False) as block:values.append(block[k])
  return np.concatenate(values)
 offsets=np.r_[0,np.cumsum(join('counts'))]
 cameras=join('cameras');desc=join('desc')
 if len(desc)>2300000:raise ValueError('Index byte ceiling')
 for k,v in dict(offsets=offsets,cameras=cameras,xyz=join('xyz'),desc=desc).items():np.save(INDEX/(k+'.npy'),v)
 mean,axes=[np.load(INDEX/(k+'.npy')) for k in ('mean','axes')]
 step=4
 coarse=np.ascontiguousarray((rootsift(desc[::step])-mean)@axes.T,dtype='f')
 labels=np.searchsorted(offsets[1:],np.arange(0,len(desc),step),side='right').astype('i4')
 np.save(INDEX/'coarse.npy',coarse);np.save(INDEX/'labels.npy',labels)
 cv2.setRNGSeed(20261219)
 tree=cv2.flann_Index(coarse,dict(algorithm=1,trees=3))
 tree.save(str(INDEX/'coarse.idx'))
 meta=read(OLD/'index.json')
 assert meta['revision']==REV
 info=dict(revision=REV,focal=201.,instances=meta['instances'],centers=CENTERS,grid=16,halfWidth=80,sites=len(cameras),features=len(desc),coarse=len(coarse),sha={p.name:digest(p) for p in INDEX.iterdir() if p.suffix in ('.npy','.idx','.npz')})
 write(INDEX/'index.json',info)
 m=SourceBlockLocator(INDEX,REV,201.)
 assert len(m.cameras)==len(cameras) and offsets[-1]==len(desc)
 print('Verified',len(cameras),len(desc),m.signature,flush=True)
 for f in files:
  if f.resolve().parent==TEMP and not f.is_symlink() and f.name.startswith('block-'):f.unlink()
if __name__=='__main__':build()
