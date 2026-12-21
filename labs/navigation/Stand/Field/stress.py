"""Repeatable light, occlusion, tilt and frame-drop trials. Negative control with no image updates."""
from Field.viswalk import *
class Mixed(Camera):
    transitions=[(37.,'day'),(118.,'night'),(212.,'mobile-slot'),(288.,'fog'),(480.,'day'),(669.,'night'),(845.,'fog')]
    drops=[(18.,18.52),(147.,147.42),(521.,521.44),(906.,906.55)]
    def __init__(self,*args):
        super().__init__(*args);self.count=0;self.t=0.;self.base=self.pitch
    def clock(self,now):
        self.t=now
        self.pitch=self.base+.016*math.sin(now*.88)+.003*math.sin(now*6)
        if self.count<len(self.transitions)and self.transitions[self.count][0]<=now:
            self.weather=self.transitions[self.count][1]
            self.page.evaluate('w=>{field.profile(w)}',self.weather)
            self.count+=1
    def pixels(self,offset):
        if any(a<=self.t<b for a,b in self.drops):return None
        return super().pixels(offset)
    def perturb(self,v,w,t):
        return v*(1.053+.027*math.sin(.63*t)),w*.968+.018*(v>.2)

class Blackout(Mixed):
    drops=[(12.,60.)]
def without_feedback(name):
    arc,marks,spawn=load_course(name)
    robot=Pose(spawn[:3].tolist(),float(spawn[3]))
    dead=Pose(robot.xyz.copy(),robot.yaw)
    controller=Walker(arc,marks)
    errors=[];trail=[];dist=0.
    with walking_mesh()as nav:
        for i in range(30*240):
            v,w=controller.command(dead,DT)
            old=robot
            live=Camera.perturb(None,v,w,i*DT)
            robot,ds,_=apply(nav,robot,*live,slide=True)
            dead=nominal(dead,v,w)
            dist+=ds
            errors.append(xy(robot.xyz,dead.xyz))
            if i%30==0:trail.append([int(i*DT),scale(dist),scale(errors[-1])])
            if errors[-1]>=5:break
    print(name,'negative control',scale(dist),scale(errors[-1]),scale(i*DT),flush=True)
    stats_=dict(route=name,elapsed=scale(i*DT),meters=scale(dist),terminalError=scale(errors[-1]),series=trail)
    write(RUNS/f'negative-{name}.json',stats_)
    return stats_

if __name__=='__main__':
    for name in ['quarter-material','open-steppe-4','open-lake-10']:without_feedback(name)
    run_trial('quarter-material','fog','visual-city-mixed',seed=9021,camera_factory=Mixed)
    run_trial('open-steppe-10','night','visual-steppe-mixed',seed=125,camera_factory=Mixed)
    run_trial('open-lake-10','day','visual-blackout',seed=812,duration=25,camera_factory=Blackout)
