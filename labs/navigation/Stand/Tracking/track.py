"""Refresh trusted map landmarks from today's independent frame, without extending motion on a lost pose."""
from refresh import *
from scripts.pilot.world_map_lab.walking_camera_rotation import yaw_projection
from paths_mobile import TEMP
import json
log=logging.getLogger('refresh')
log.setLevel(logging.INFO)
log.propagate=False
log.addHandler(RotatingFileHandler(TEMP/'relocalize.log',maxBytes=512*1024,backupCount=1,encoding='utf8'))
class MapCache:
 def __init__(self):
  self.pool=ThreadPoolExecutor(1)
  self.last=None
  self.lock=threading.Lock()
 def get(self,eye):
  xy=np.array(eye[:2])
  with self.lock:
   if not self.last or (np.linalg.norm(self.last[0]-xy)>45 and self.last[1].done()):
    self.last=(xy,self.pool.submit(new_scene,list(eye)))
   center,job=self.last
   if not job.done() or np.linalg.norm(center-xy)>55:return None
   return job.result()
cache=MapCache()
class MapTrack(WalkingReferenceTrack):
 def seed(self,gray,bank,pose,points,clock):
  super().seed(gray,bank,pose,points,clock)
  if pose and 'eye' in pose:cache.get(pose['eye'])
 def locate(self,gray,clock):
  if self.anchor is None:return
  stamp,previous,old,points=self.frame
  since=clock-self.anchor[0];dt=clock-stamp
  pose=super().locate(gray,clock)
  if dt<=0 or dt>.9 or old.shape!=gray.shape or since>4.0:return pose
  prior=pose or previous
  if pose and since<.65 and pose['supports']>=110 and math.dist(prior['eye'],self.anchor[1]['eye'])<1.6:return pose
  if 'pitch' not in prior:return pose
  start=time.monotonic()
  d=dict(at=round(clock,3),age=round(since,3),dt=round(dt,3),before=len(points['pixels']),lk=pose.get('supports') if pose else None)
  try:
   s=cache.get(prior['eye'])
   if s is None:d['rejection']='warming';return pose
   if pose is None:
    cyl=yaw_projection(201.)
    turn=cyl.delta(cyl.strip(old),cyl.strip(gray))
    d['turn']=None if turn is None else round(float(turn),4)
    if turn is not None and abs(turn)>.018:
     prior={**prior,'heading':math.remainder(prior['heading']+turn,math.tau)}
   got=refresh(s,gray,prior,d)
   if not got:return pose
   found,bank,fit=got
   delta=math.dist(found['eye'],previous['eye'])
   if (delta>.25+2.8*dt or abs(found['eye'][2]-previous['eye'][2])>.30 or
       abs(math.remainder(found['heading']-previous['heading'],math.tau))>.18+dt or
       (pose and d['delta']>.48)):
    d['rejection']='continuity';return pose
   super().seed(gray,bank,found,fit,clock)
   d['status']='refresh'
   return found
  except Exception as e:
   d['rejection']=type(e).__name__+' '+str(e)[:150]
   return pose
  finally:
   d['ms']=round(1000*(time.monotonic()-start),1)
   log.info(json.dumps(d))
def activate():
 from scripts.pilot.world_map_lab import world_walk_trip
 world_walk_trip.WalkingReferenceTrack=MapTrack
