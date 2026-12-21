"""Local rejection checks with intentionally wrong pose proposals. These do not replace blind evaluation."""
from refresh import *
from paths_mobile import write
root=Path(__file__).parent
eye=np.array([-170.5317454,633.653662,12.675])
s=new_scene(eye)
results=[]
for m in ('day','fog','night','mobile-slot'):
 g=cv2.imread(str(root/(m+'-fixed.jpg')),0)
 im=cv2.resize(g,(640,360),interpolation=cv2.INTER_AREA)
 for dx,dy,turn in [(12,0,0),(-12,0,0),(0,17,0),(0,-17,0),(0,0,1.57),(0,0,-1.57)]:
  log={}
  cv2.setRNGSeed(7)
  p=dict(eye=eye+[dx,dy,0],heading=1.26+turn,pitch=-.035,focalAt640=201)
  r=refresh(s,im,p,log)
  results.append(dict(mode=m,offset=[dx,dy,turn],accepted=r is not None,**log))
write(root/'negative-checks.json',results)
print('Accepted',sum(x['accepted'] for x in results),'of',len(results))
