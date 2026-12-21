"""Evaluate absolute matching on controlled pose offsets without changing game data."""
import refresh as r
from map_view import *
from paths_mobile import write
root=Path(__file__).resolve().parent
def local(g):
 f=g.astype('f')
 smooth=cv2.GaussianBlur(f,(0,0),3.)
 d=f-smooth
 std=np.sqrt(cv2.GaussianBlur(d*d,(0,0),5.)+12.)
 return np.uint8(np.clip(128+43*d/std,0,255))
def soft(g):
 f=g.astype('f')
 smooth=cv2.GaussianBlur(f,(0,0),6.)
 d=f-smooth
 std=np.sqrt(cv2.GaussianBlur(d*d,(0,0),8.)+10.)
 return np.uint8(np.clip(128+43*d/std,0,255))
def test():
 initial=r.baseline
 eye=np.array([-170.5317454,633.653662,12.675])
 s=new_scene(eye)
 rows=[]
 for kind in ['day','night','fog','mobile-slot']:
  g=cv2.imread(str(root/(kind+'-fixed.jpg')),0)
  gray=cv2.resize(g,(640,360),interpolation=cv2.INTER_AREA)
  for dist in [.05,.48,.96]:
   prior=dict(eye=eye+[.03,-dist,.02],heading=1.263,pitch=-.036,focalAt640=201)
   cache={}
   class Cache:
    def view(self,*args,**kw):
     if 'v' not in cache:cache['v']=s.view(*args,**kw)
     return cache['v']
   for method in (initial,local,soft):
    cv2.setRNGSeed(7)
    d={};result=r.refresh(Cache(),gray,prior,d,methods=(method,))
    error=math.dist(result[0]['eye'],eye) if result else None
    rows.append(dict(mode=kind,offset=dist,method=method.__name__,error=error,**d))
   print(kind,dist,[(v['method'],v.get('inliers'),round(v['error'],3) if v['error'] is not None else None) for v in rows[-3:]],flush=True)
 write(root/'contrast-test.json',rows)
if __name__=='__main__':test()
