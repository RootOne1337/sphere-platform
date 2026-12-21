"""Visual scooter trial. Only an unlabelled RGB feed and commands cross into the observer.
The road map gives the requested route, not a measured pose. Ground truth is used in evaluation.
"""
from Field.viswalk import Camera, Tracker, viewer, Spectrum, cold
from Field.finish import *
from Field import axis_audit, scooter
from Field.bike_line import report as paint_fit
from collections import Counter

class CameraOnBike(Camera):
    def __init__(self,*args):
        super().__init__(*args)
        self.tilt=self.pitch
    def clock(self,now):
        # A stabilized mount with small residual pitch oscillation.
        self.pitch=self.tilt+.0035*math.sin(4.5*now)
    def perturb(self,speed,steer,t):
        v=speed*(1.013+.011*math.cos(.28*t))
        u=steer*.993+.00088*math.sin(.31*t)+.00060
        return v,limit(u,-LIMIT,LIMIT)

class Observer(Tracker):
    def road_profile(self,line):
        # A map height is systematically offset from the drive surface. Predict its change only.
        self.profile=line
        self.metres=0.
        self.slope=0.
    def advance(self,v,w):
        if not hasattr(self,'profile'):
            self.pose=predict(self.pose,v,w)
            return
        p=self.pose
        line=self.profile
        _,u,_=line.project(p.xyz,self.metres,1.4,2.4)
        a=max(0.,u-2.0);b=min(line.total,u+2.0)
        self.slope=limit((line.at(b)[2]-line.at(a)[2])/(b-a),-.25,.25)
        q=predict(p,v,w,grade=self.slope)
        _,self.metres,_=line.project(q.xyz,u,.4,.9)
        q.xyz[2]+=self.slope*(self.metres-u)
        self.pose=q

def sense(camera,observer,now,actual,timing=None):
    start=time.perf_counter()
    prep=readout=verification=0.
    for j,offset in enumerate((0.,-math.pi*.5,math.pi*.5)):
        stage=time.perf_counter()
        observer.prepare(offset,observer.width if not offset else 400)
        ready=time.perf_counter()
        frame=camera.pixels(offset)
        encoded=time.perf_counter()
        feedback=observer.observe(frame)
        prep+=ready-stage;readout+=encoded-ready;verification+=time.perf_counter()-encoded
        if feedback.ok:break
    if timing is not None:timing.append([now,prep,readout,verification])
    est=observer.pose
    return (now,feedback.ok,feedback.points,feedback.ratio,feedback.move,feedback.view,
            xy(actual.xyz,est.xyz),actual.xyz[2]-est.xyz[2],math.degrees(angle(actual.yaw-est.yaw)),
            time.perf_counter()-start,j+1),feedback.reject

def loop(nav,cam,observer,line,road,marks,hz=6,top=TOP,terminal_solve=True,seconds=0.):
    if terminal_solve:
        factory,plans=end_pilot(nav,road,line)
    else:factory,plans=Pilot,[]
    pilot=factory(line,marks,top)
    length=near=peak=changed=0.;proofs=[]
    trace=[];events=[];visits=[[0,0.,0.]];rejections=Counter();timing=[]
    next_tick=0;misses=0;holds=0;settled=0;reason='budget'
    cadence=round(30/hz)
    if cadence*hz!=30:raise ValueError('Observation rate must divide the physics rate')
    t=time.perf_counter()
    grade=wheel_contact(nav,cam.body.xyz,cam.body.yaw)
    if grade is None:raise ValueError('Start has no wheel support')
    for i in range(math.ceil((line.total/2.5+len(marks)*8+20)/DT)):
        now=DT*i;p=cam.body
        cam.clock(now)
        if i>=next_tick:
            begin=time.perf_counter()
            cam.prepare()
            warm=time.perf_counter()-begin
            event,why=sense(cam,observer,now,p,timing)
            timing[-1].append(warm)
            events.append(event)
            if event[1]:misses=0
            else:misses+=1;rejections[why]+=1
            next_tick=i+(cadence if not misses else min(2,cadence))
            if len(events)%180==0:
                print('obs',len(events),'t',round(now,1),'ride',round(length,1),'err',round(event[6],4),
                      'holds',holds,'wall',round(time.perf_counter()-t,1),flush=True)
        estimate=observer.pose
        if misses>1:
            v,w=0.,move(estimate.steer,0.,.75*DT);holds+=1
        else:v,w=pilot.command(estimate,DT)
        if pilot.state=='stop'and len(visits)==pilot.index:
            visits.append([pilot.index,scale(now),scale(xy(p.xyz,line.at(marks[pilot.index])))])
        err,_,_=line.project(p.xyz,pilot.s,2.,2.)
        _,near,side=road.project(p.xyz,near,2.,12.)
        trace.append((now,*p.xyz,p.yaw,p.speed,p.rot,length,pilot.s,pilot.index,p.steer,p.lean,
                      grade,side,near,err,v,*estimate.xyz,estimate.yaw,estimate.speed,estimate.rot,w))
        if pilot.state in ('arrived','overshot'):reason=pilot.state;break
        if seconds and now>=seconds:reason='test_limit';break
        settled=settled+1 if misses>1 and estimate.speed<.015 else 0
        if misses>=8 and settled>=16:reason='lost_visual';break
        observer.advance(v,w)
        q,r=apply_bike(nav,p,*cam.perturb(v,w,now),grade,proofs=proofs)
        if q is None:reason=r;break
        length+=xy(p.xyz,q.xyz);cam.body=q;grade=r
        if pilot.s>peak+.42:changed=now;peak=pilot.s
        if now-changed>5.:reason='no_progress';break
    wall=time.perf_counter()-t;a=np.array(trace);ev=np.array(events)
    row=scooter.summary(road,line,marks,trace,proofs,reason,visits)
    error=np.linalg.norm(a[:,1:3]-a[:,17:19],axis=1)
    row.update(solver=plans,bearing=scale(math.degrees(angle(a[-1,4]-road.heading(road.total)))),
        goal=scale(xy(a[-1,1:4],line.p[-1])),matched=int(ev[:,1].sum()),cameras=cam.transforms,holds=holds,
        seconds=scale(wall),hzActual=scale(len(events)/wall),rate=hz,rejections=dict(rejections),sideLooks=int(np.sum(ev[:,10]-1)),
        observationFrames=len(events),sensing=stats(ev[:,9]),meshRefresh=observer.rebuild,mapSeconds=scale(observer.total_load),
        scans=stats(ev[:,2]),xyError=stats(error),zError=stats(abs(ev[:,7])),yawError=stats(abs(ev[:,8])),
        worst=[scale(u)for u in a[error.argmax()]],last=[scale(u)for u in a[-1]],loads=cam.reloads,
        evalOnly=True,initialPrior=False,actuatorBias=True,discardedAreas=observer.abandoned,
        cacheWait=stats(observer.cache_wait),overBudget=int((ev[:,9]>1./hz).sum()))
    # The finite divider audit supersedes the older local normal diagnostic at corners.
    for k in ('offside','outsideJunction','axisOverlap','axisOverlapOutsideJunction','right'):
        row.pop(k,None)
    check=axis_audit.score(road,a)
    row.update(offside=check['negative'],axisOverlap=check['bodyOverlap'],axisOverlapOutsideJunction=check['outsideJunction'],
               right=check['axis'],body=check['body'],turns=check['observedTurns'])
    times=np.asarray(timing)
    names=('map','sense','verification','webglLoad')
    row.update(stageTiming={name:dict(percentiles=stats(times[:,j]),late=int((times[:,j]>1/hz).sum()))
                            for j,name in enumerate(names,1)},allLate=int((times[:,1:].sum(1)>1/hz).sum()))
    return trace,events,row,check,times

def drive(name,weather,tag,seed=610,hz=6,width=320,seconds=0.,camera_factory=CameraOnBike,
          bank=None,detector=cold,top=TOP,terrain=True,observer_factory=Observer):
    # The simulator owns the spawn state. The matcher cannot read it or the itinerary.
    f=RUNS/(name+'.npz');src=read(RUNS/(name+'.json'))
    if digest(f)!=src['trace']['sha256']:raise ValueError('Route checksum')
    ground=np.load(f)
    spawn=ground['pose'][0,1:5]
    start=Pose(spawn[:3].tolist(),float(spawn[3]))
    pitch=float(np.random.default_rng(seed).uniform(-.165,-.08))
    print(name,weather,tag,hz,width,flush=True)
    if bank is None:bank=Spectrum()
    with road_nav() as mesh,viewer() as page:
        cam=camera_factory(page,weather,start,pitch)
        t=time.perf_counter()
        images=[cam.pixels(-i*math.pi/4) for i in range(8)]
        sweep_time=time.perf_counter()-t
        fix,scene,initial=detector(bank,images)
        print('cold',initial['accepted'],initial['total'],'sweep',round(sweep_time,3),'load',cam.reloads[0]['seconds'],flush=True)
        record=dict(route=name,condition=weather,detector=initial,captureTime=scale(sweep_time),observerWidth=width,
                    loadIndex=scale(bank.init),seed=seed,camera=camera_factory.__name__,top=top,terrain=terrain)
        del bank
        if not fix:
            write(RUNS/(tag+'.json'),dict(**record,result='rejected_start'));return
        road=Arc(src['road']);line=Arc(ground['path']);marks=src['stations'].copy();marks[-1]=line.total
        tracker=observer_factory(fix,scene,width);del scene
        record['observer']=type(tracker).__name__
        try:
            if xy(tracker.pose.xyz,line.p[0])>1.0:
                write(RUNS/(tag+'.json'),dict(**record,result='outside_route'));return
            if terrain:tracker.road_profile(line)
            result=loop(mesh,cam,tracker,line,road,marks,hz,top,terminal_solve=len(marks)>2,seconds=seconds)
        finally:tracker.close()
        trace,updates,summary,check,times=result
        if 'paint'in src:record['paint']=check_mark(trace,paint_fit(),1 if name.endswith('north')else -1)
        record.update(road=plain(road.p),widthFromAxis=src['widthFromAxis'])
        np.savez_compressed(RUNS/(tag+'-observations.npz'),events=updates,stages=times)
        run=save_run(tag,summary,trace,line.p,record)
        write(RUNS/(tag+'-axis.json'),dict(**check,trace=run['trace']))
        print(summary['result'],summary['distance'],len(summary['visits']),'max xy',summary['xyError']['max'],
              'goal',summary['goal'],'yaw',summary['bearing'],'clearance',summary['body']['min'],'failed',summary['rejections'],
              'paint',record.get('paint'),flush=True)
        return run
if __name__=='__main__':
    atlas=Spectrum()
    for i,key in enumerate(sys.argv[1:]or ['dock-0']):
        name,weather=(key.split('@')if '@'in key else (key,'day'))
        from Field.trial_set import SETUPS
        seed=next((x[2]for x in SETUPS if x[:2]==(name,weather)),610+i)
        drive(name,weather,'climb-'+name+'-'+weather,seed=seed,bank=atlas)
