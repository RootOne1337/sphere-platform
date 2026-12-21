"""Short-range relocalization against an independent CPU render of the existing map.
Only consumes camera frames and the preceding visual estimate. Rejects ambiguous fits.
"""
from map_view import *
from scripts.pilot.world_map_lab.live_destination_atlas import WalkingReferenceTrack
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import logging
from logging.handlers import RotatingFileHandler
def baseline(g):
 return cv2.createCLAHE(clipLimit=2.,tileGridSize=(12,8)).apply(g)
def normalize(g):
 # Local contrast suppresses changes in absolute brightness and fog.
 f=g.astype('f')
 detail=f-cv2.GaussianBlur(f,(0,0),3.)
 sigma=np.sqrt(cv2.GaussianBlur(detail*detail,(0,0),5.)+12.)
 return np.uint8(np.clip(128+43*detail/sigma,0,255))
def pair(a,b,depth,transform=None):
 # Optimize tracks in both directions. No coordinates of the simulated camera are used.
 transform=transform or normalize
 a,b=transform(a),transform(b)
 mask=np.uint8((depth>1.3)&(depth<115))*255
 mask[:18]=0;mask[-12:]=0
 pts=cv2.goodFeaturesToTrack(a,1100,.003,5,mask=mask,blockSize=5)
 if pts is None or len(pts)<40:return None
 pts=pts[:,0]
 opts=dict(winSize=(17,17),maxLevel=2,criteria=(3,24,.01))
 dest,st,err=cv2.calcOpticalFlowPyrLK(a,b,pts,None,**opts)
 back,ok,_=cv2.calcOpticalFlowPyrLK(b,a,dest,None,**opts)
 keep=(st.ravel()>0)&(ok.ravel()>0)&(np.linalg.norm(back-pts,axis=1)<.9)
 keep&=np.linalg.norm(dest-pts,axis=1)<28
 keep&=(dest[:,0]>3)&(dest[:,0]<636)&(dest[:,1]>3)&(dest[:,1]<356)
 return pts[keep],dest[keep]
def refresh(s,gray,prior,log,methods=None):
 eye=np.array(prior['eye'],float)
 if gray.shape!=(360,640) or abs(prior.get('focalAt640',0)-201)>1:return None
 rgb,depth,rays=s.view(eye,prior['heading'],prior['pitch'],weather='night-fog' if np.median(gray[::8,::8])<72 else 'day')
 ref=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
 # In bright scenes use CLAHE first. On a poor fit retry the same map rays
 # with contrast-normalized gradients. Both fits must pass identical checks.
 if methods is None:
  methods=(baseline,normalize) if float(np.median(gray[::8,::8]))>=87 else (normalize,baseline)
 for transform in methods:
  attempt={'method':transform.__name__}
  got=fit_render(ref,gray,depth,rays,eye,prior,attempt,transform)
  log.update(attempt)
  if got is not None:
   log.pop('rejection',None)
   return got
  if attempt.get('rejection') in ('cell_pose_disagrees','invalid_camera_orientation','descriptor_pose_disagrees'):break
 return None
def fit_render(ref,gray,depth,rays,eye,prior,log,transform):
 m=pair(ref,gray,depth,transform)
 if m is None:log['rejection']='no_pairs';return
 src,dst=m;log['pairs']=len(dst)
 if len(src)<36:log['rejection']='few_pairs';return
 x,y=src.astype(np.int32).T
 world=rays[y,x]*depth[y,x,None]
 bank=bank_at(eye);fit={}
 # Independent camera fit uses the existing surface spread, grid and residual gates.
 pose=bank.solve_with_camera(camera_matrix(),world,dst,None,inliers=fit,diagnostics=log)
 if pose is None:return
 delta=math.dist(eye,pose['eye'])
 log.update(delta=round(delta,3),inliers=len(fit['pixels']),dyaw=round(math.remainder(pose['heading']-prior['heading'],math.tau),4))
 if len(fit['pixels'])<36 or len(fit['pixels'])<.43*len(src) or delta>1.5 or abs(log['dyaw'])>.18 or abs(eye[2]-pose['eye'][2])>.25:
  log['rejection']='refinement_inconsistent';return
 return pose,bank,fit
if __name__=='__main__':
 root=Path(__file__).parent
 eye=np.array([-170.5317454,633.653662,12.675])
 s=new_scene(eye)
 for filename in ['day','fog','night','mobile-slot']:
  g=cv2.imread(str(root/(filename+'-fixed.jpg')),0)
  gray=cv2.resize(g,(640,360),interpolation=cv2.INTER_AREA)
  for dist in [0,.15,.50,.9]:
   prior=dict(eye=eye+[.03,-dist,.02],heading=1.263,pitch=-.036,focalAt640=201)
   d={};r=refresh(s,gray,prior,d)
   print(filename,dist,d,round(math.dist(r[0]['eye'],eye),3) if r else '-',flush=True)
