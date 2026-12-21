"""Closed-loop simulator. The only feedback crossing the camera boundary is a colour image."""
from Field.tracker import *
from Field.material import *
from Field.open_walk import *
from Field.render import *
from dataclasses import asdict
import argparse

class Camera:
    def clock(self,now):
        pass
    def __init__(self,page,weather,start,tilt):
        self.body=start;self.page=page;self.pitch=tilt;self.weather=weather
        self.transforms=0;self.reloads=[];self.last=None
        page.evaluate("""()=>{
            const c=document.createElement('canvas'),g=c.getContext('2d',{alpha:false});
            c.width=640;c.height=360;
            field.capture=pose=>{
                field.assets.draw(pose);g.drawImage(field.cameraCanvas,0,0,640,360);
                return c.toDataURL('image/jpeg',.965).split(',')[1];
            }
        }""")
        self.prepare()
    def prepare(self):
        if self.last is None or xy(self.body.xyz,self.last)>136:
            self.reloads.append(load_area(self.page,self.body.xyz,self.weather))
            self.last=self.body.xyz[:2]
    def packet(self,offset):
        x,y,z=self.body.xyz
        self.transforms+=1
        raw=self.page.evaluate('p=>field.capture(p)',[x,y,z+1.55,angle(self.body.yaw+offset),self.pitch])
        data=np.frombuffer(base64.b64decode(raw),'u1')
        return data
    def pixels(self,offset):
        im=cv2.imdecode(self.packet(offset),1)
        if im.shape!=(360,640,3):raise ValueError('invalid camera')
        return im
    def perturb(self,v,w,t):
        # Mild unknown actuator bias and time variation. Deliberately different from nominal odometry.
        speed=v*(1.021+.012*math.sin(.66*t))
        turn=w*.984+(.009+.007*math.cos(.23*t))*(v>0)
        return speed,turn

def load_course(name):
    trace=np.load(RUNS/(name+'.npz'))
    job=read(RUNS/(name+'.json'))
    return Arc(trace['path']),job['stations'],trace['pose'][0,1:5]

def walk_camera(nav,camera,observer,guide,marks,hz,limit_s):
    controller=Walker(guide,marks)
    total=0.;last_progress=0.;peak=0.;stalled=0;missed=0;holds=0;settled=0
    trace=[];events=[];visits=[[0,0.,0.]];reason='budget'
    cadence=round(30/hz);next_tick=0;start=time.perf_counter();cpu=0.
    for i in range(math.ceil(guide.total*2.7/DT)):
        now=DT*i
        actual=camera.body
        camera.clock(now)
        if i>=next_tick:
            camera.prepare()
            tick=time.perf_counter()
            details=[]
            for offset in (0.,math.pi*.5,-math.pi*.5):
                observer.prepare(offset,observer.width if not offset else 400)
                feedback=observer.observe(camera.pixels(offset))
                details.append(feedback)
                if feedback.ok:break
            if feedback.ok:missed=0
            else:missed+=1
            next_tick=i+cadence if not missed else i+max(2,cadence//3)
            estimate=observer.pose
            # Evaluation is read-only. The pilot never sees these residuals.
            events.append((now,feedback.ok,feedback.points,feedback.ratio,feedback.move,feedback.view,
                xy(actual.xyz,estimate.xyz),actual.xyz[2]-estimate.xyz[2],math.degrees(angle(actual.yaw-estimate.yaw)),
                time.perf_counter()-tick,len(details)))
            if len(events)%90==0:
                print('observation',len(events),'t',round(now,1),'walk',round(total,1),'s',round(controller.s,1),
                      'error',round(events[-1][6],3),'held',holds,'wall',round(time.perf_counter()-start,1),flush=True)
        estimate=observer.pose
        if missed>1:
            v,w=0.,0.;holds+=1
        else:v,w=controller.command(estimate,DT)
        if controller.state=='stop'and len(visits)==controller.index:
            visits.append([controller.index,scale(now),scale(xy(actual.xyz,guide.at(marks[controller.index])))])
        trace.append((now,*actual.xyz,actual.yaw,actual.speed,actual.rot,total,controller.s,controller.index,
               *estimate.xyz,estimate.yaw,estimate.speed,estimate.rot,v,w))
        # A biased actuator can take longer to brake than the command-only predictor.
        settled=settled+1 if missed>1 and estimate.speed<.015 else 0
        if missed>8 and settled>=16:reason='lost_visual';break
        if controller.state=='arrived':reason='arrived';break
        if limit_s and now>=limit_s:reason='test_limit';break
        observer.advance(v,w)
        command=camera.perturb(v,w,now)
        camera.body,ds,off=apply(nav,actual,*command,slide=True)
        if off>.003:stalled+=1
        if controller.s>peak+.12:last_progress=now;peak=controller.s
        total+=ds
        if now-last_progress>8.:reason='no_progress';break
    timings=time.perf_counter()-start
    t=np.array(trace);ev=np.array(events)
    if not len(t):raise RuntimeError('No trajectory')
    xyerr=np.linalg.norm(t[:,1:3]-t[:,10:12],axis=1)
    summary=dict(result=reason,time=scale(t[-1,0]),distance=scale(t[-1,7]),progress=scale(t[-1,8]),plan=scale(guide.total),
        deflections=stalled,visits=visits,stations=marks,rate=hz,holds=holds,observationFrames=len(events),
        matched=int(ev[:,1].sum()),cameras=camera.transforms,sideLooks=int(np.sum(ev[:,10]-1)),hzActual=scale(len(events)/timings),
        seconds=scale(timings),sensing=stats(ev[:,9]),meshRefresh=observer.rebuild,mapSeconds=scale(observer.total_load),
        scans=stats(ev[:,2]),xyError=stats(xyerr),zError=stats(abs(ev[:,7])),yawError=stats(abs(ev[:,8])),
        worst=[scale(u)for u in t[xyerr.argmax(),:14]],last=[scale(u)for u in t[-1,:14]],loads=camera.reloads,
        evalOnly=True,initialPrior=False,actuatorBias=True,discardedAreas=observer.abandoned,
        cacheWait=stats(observer.cache_wait),overBudget=int((ev[:,9]>1./hz).sum()))
    return trace,events,summary

def run_trial(name,weather,tag,hz=3,width=288,duration=0,seed=5,camera_factory=Camera,bank=None,detector=cold,planner=None):
    if planner is None:guide,marks,spawn=load_course(name)
    else:
        # Simulation starts from a fixture. The planner is not supplied with that pose or trace.
        fn=RUNS/(name+'.npz')
        if digest(fn)!=read(RUNS/(name+'.json'))['trace']['sha256']:raise ValueError('Spawn trace changed')
        spawn=np.load(fn)['pose'][0,1:5]
    start=Pose(spawn[:3].tolist(),float(spawn[3]))
    tilt=float(np.random.default_rng(seed).uniform(-.165,-.08))
    print(name,weather,tag,'hz',hz,'width',width,flush=True)
    if bank is None:bank=Spectrum()
    with walking_mesh()as nav,viewer()as page:
        camera=camera_factory(page,weather,start,tilt)
        t=time.perf_counter()
        images=[camera.pixels(-i*math.pi/4)for i in range(8)]
        sweep_time=time.perf_counter()-t
        fix,scene,initial=detector(bank,images)
        print('cold',initial['accepted'],initial['total'],'sweep',round(sweep_time,3),'load',camera.reloads[0]['seconds'],flush=True)
        record=dict(route=name,condition=weather,detector=initial,captureTime=scale(sweep_time),
                    observerWidth=width,loadIndex=scale(bank.init),seed=seed,camera=camera_factory.__name__)
        del bank
        if not fix:
            write(RUNS/(tag+'.json'),dict(**record,result='rejected_start'));return
        tracker=Tracker(fix,scene,width);del scene
        try:
            if planner is not None:
                pt=time.perf_counter()
                try:guide,marks,method=planner(nav,tracker.pose.xyz.copy())
                except ValueError as ex:
                    write(RUNS/(tag+'.json'),dict(**record,result='no_route',reason=str(ex)))
                    print('planner refused',str(ex),flush=True);return
                record['livePlan']=dict(**method,seconds=scale(time.perf_counter()-pt))
                print('new plan',scale(guide.total),len(marks),record['livePlan']['seconds'],flush=True)
            if xy(tracker.pose.xyz,guide.p[0])>1.0:
                write(RUNS/(tag+'.json'),dict(**record,result='outside_route'));return
            trace,updates,summary=walk_camera(nav,camera,tracker,guide,marks,hz,duration)
        finally:tracker.close()
        if name=='quarter-material':
            with original_surface(nav)as surface:
                summary['grade']=approved(surface,trace,path_guide()[1],step=3)
        else:
            with pavement(nav)as surface:summary['surfaces']=audit(surface,[q[1:4]for q in trace],stride=3)
        np.savez_compressed(RUNS/(tag+'-observations.npz'),events=updates)
        save_run(tag,summary,trace,guide.p,record)
        print(summary['result'],summary['distance'],len(summary['visits']),summary['xyError'],summary['seconds'],
              summary.get('grade',summary.get('surfaces',{})).get('meters'),flush=True)

if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('route');a.add_argument('weather');a.add_argument('tag')
    a.add_argument('--hz',type=int,default=3);a.add_argument('--width',type=int,default=288)
    a.add_argument('--duration',type=int,default=0);a.add_argument('--seed',type=int,default=5)
    q=a.parse_args()
    run_trial(q.route,q.weather,q.tag,q.hz,q.width,q.duration,q.seed)
