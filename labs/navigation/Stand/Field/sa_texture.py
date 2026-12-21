"""Rare static-surface votes on the full spherical input. The dictionary contains features only."""
from Field.sa_wide import raw_sweep
from Field.material_match import SurfaceSearch,rank
from Field.surfaces import scene_db
from Field.bundle import unit_rays
from Field.sa_sweep import *
from collections import Counter
import re
def native_query(sw):
 images,az=sw.original
 def observe_1(arg):
  fr,yaw=arg
  g=gray(cv2.resize(fr,(640,360),interpolation=cv2.INTER_AREA))
  sift=cv2.SIFT_create(nfeatures=370,contrastThreshold=.013,nOctaveLayers=3,edgeThreshold=13)
  kp,d=sift.detectAndCompute(cv2.createCLAHE(clipLimit=1.8,tileGridSize=(4,4)).apply(g),None)
  if d is None:return
  coords=np.array([p.pt for p in kp])
  return unit_rays(coords,yaw,sw.pitch,sw.focal640),np.sqrt(d/(d.sum(1,keepdims=True)+1.e-7)),np.array([[v.size,v.angle,v.response]for v in kp])
 which=np.unique(np.abs((np.arange(12)[:,None]*math.tau/12+az[None,:]+math.pi)%math.tau-math.pi).argmin(1))
 with ThreadPoolExecutor(max_workers=3)as workers:res=[o for o in workers.map(observe_1,[(images[j],az[j])for j in which])if o]
 if not res:raise ValueError('No visual features')
 rays,d,s=map(np.vstack,zip(*res))
 chosen=np.argsort(-s[:,2])
 _,i=np.unique(np.rint(rays[chosen]*85).astype('i4'),axis=0,return_index=True)
 keep=chosen[np.sort(i)[:2352]]
 return rays[keep],d[keep],s[keep]

def match(bank,sw):
 start=time.perf_counter()
 rays,desc,s=native_query(sw)
 mid=time.perf_counter()
 ix,v=bank.match(desc);end=time.perf_counter()
 return dict(rays=rays,s=s,ix=ix,v=v),[scale(mid-start),scale(end-mid)]

def probe(bank,name):
 if not re.fullmatch('[a-z0-9-]+',name):raise ValueError(name)
 sw,_=raw_sweep(*packet(name),1)
 path=CACHE/f'{name}-material-wide-v1.npz'
 if not path.exists():
  raw,secs=match(bank,sw)
  np.savez_compressed(path,**raw,seconds=secs,source=digest(NATIVE/f'{name}-ring.npz'))
 with np.load(path,allow_pickle=False)as data:
  if str(data['source'])!=digest(NATIVE/f'{name}-ring.npz'):raise ValueError('Different source')
  result=rank(bank,data['rays'],data['ix'],data['v'])
  print(name,len(data['rays']),data['seconds'].tolist(),flush=True)
 with scene_db() as db:
  out=[]
  for t,w,c,models in result['textures'][:25]:
   rows=db.execute('select x,y,z from instance where model in ('+','.join(['?']*len(models))+')',models).fetchall()
   if rows:out.append(dict(texture=t,count=c,score=w,centres=rows))
 return out

if __name__=='__main__':
 bank=SurfaceSearch()
 for name in sys.argv[1:]or [f'offset-{k:02d}'for k in range(14)]:
  data=probe(bank,name)
  truth=read(NATIVE/f'{name}-truth.json')
  p=next(s[13:16]for s in truth['skeleton']if s[0]>=0)
  hits=[[v['texture'],v['count'],round(v['score'],1),len(v['centres']),int(min(xy(q,p)for q in v['centres']))]for v in data]
  print(hits[:5],'near',sum(h[-1]<95 for h in hits),flush=True)
