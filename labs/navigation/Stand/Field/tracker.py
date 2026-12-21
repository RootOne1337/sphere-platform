"""Short-term vision and actuator prediction, separated from the simulated camera and evaluator."""
from Field.finder import *
from Field.pedestrian import Pose,move,DT
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor

def nominal(p,v,w,dt=DT):
    # The observer knows its own commands and coarse response. It has no mesh or measured motion.
    speed=move(p.speed,v,(2.25 if v<p.speed else 1.75)*dt)
    turn=move(p.rot,w,math.radians(500)*dt)
    yaw=angle(p.yaw+(turn+p.rot)*.5*dt)
    k=p.yaw+.5*angle(yaw-p.yaw)
    ds=(speed+p.speed)*.5*dt
    dx=ds*math.cos(k);dy=ds*math.sin(k)
    return Pose([p.xyz[0]+dx,p.xyz[1]+dy,p.xyz[2]],yaw,speed,turn)

@dataclass
class Evidence:
    ok:bool
    points:int
    ratio:float
    move:float
    reject:str
    time:float
    view:int

def reference(scene,eye,h,pitch,width):
    height=width*9//16
    rgb,dep,rays=scene.view(np.array(eye),h,pitch,w=width,h=height,focal=F*width/640)
    return cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),dep,rays

def align(ref,im,h,pitch,w,side):
    g=gray(im);ht=w*9//16
    if g.shape!=(ht,w):g=cv2.resize(g,(w,ht),interpolation=cv2.INTER_AREA)
    rgb,depth,rays=ref
    pair=measure(rgb,g,depth,rays,h,pitch,w,F*w/640,side)
    if pair is None:return
    return fit([pair],nearest=.85)

def test_update(result):
    if not result:return 'few_points'
    if result['ratio']<.38 or result['inliers']<26 or result['sectors']<2:return 'few_inliers'
    if result['spread']<.0055 or result['residual']>1.17:return 'weak_geometry'
    delta=result['shift']
    if np.linalg.norm(delta[:3])>.65 or abs(delta[2])>.34 or abs(delta[3])>.080 or abs(delta[4])>.040:return 'jump'
    return ''

class Tracker:
    def __init__(self,fix,scene,width=288,height=1.55):
        self.height=height
        self.pose=Pose([fix['eye'][0],fix['eye'][1],fix['eye'][2]-height],fix['heading'])
        self.pitch=fix['pitch'];self.anchor=fix['eye'][:2]
        self.scene=scene;self.width=width
        self.workers=ThreadPoolExecutor(max_workers=1)
        self.rebuild=0;self.total_load=0.
    def close(self):
        self.workers.shutdown(wait=True);self.scene=None
    def advance(self,v,w):
        self.pose=nominal(self.pose,v,w)
    def prepare(self,offset=0.,size=None):
        p=self.pose;width=size or self.width
        eye=np.asarray(p.xyz)+[0,0,self.height]
        if xy(eye,self.anchor)>98.:
            t=time.perf_counter()
            self.scene=new_scene(eye)
            self.anchor=eye[:2].tolist();self.rebuild+=1;self.total_load+=time.perf_counter()-t
        h=angle(p.yaw+offset)
        self.future=self.workers.submit(reference,self.scene,eye,h,self.pitch,width)
        self.request=(h,self.pitch,width,int(round(offset*180/math.pi)))
    def observe(self,image):
        started=time.perf_counter()
        h,tilt,w,view=self.request
        if image is None:
            self.future.result()
            return Evidence(False,0,0.,0.,'no_image',scale(time.perf_counter()-started),view)
        r=align(self.future.result(),image,h,tilt,w,view)
        rejection=test_update(r)
        moved=0.
        if not rejection:
            x,y,z,yaw,pitch=r['shift']
            moved=math.hypot(x,y)
            p=self.pose
            p.xyz=[p.xyz[0]+x,p.xyz[1]+y,p.xyz[2]+z]
            p.yaw=angle(p.yaw+yaw)
            self.pitch+=pitch
        return Evidence(not rejection,r['inliers']if r else 0,r['ratio']if r else 0.,scale(moved),rejection,
                        scale(time.perf_counter()-started),view)
