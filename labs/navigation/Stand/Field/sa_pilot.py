"""First-person feedback test on the supplied offline course. No pose telemetry enters the controller."""
from Field.sa_vision import *
from Field.sa_session import run,CLEAN,NATIVE,status
from Field.sa_trial import Observer,record,buttons
from Field.sa_profile import preset,SOURCE_GAME,scenario
from scripts.pilot.world_map_lab.drive_browser_world import TRACK
import re,base64

class PathLine:
    def __init__(self,line):
        v=np.asarray(line,dtype=float)[:,:2]
        self.line=v[np.r_[True,np.linalg.norm(np.diff(v,axis=0),axis=1)>.0001]]
        self.delta=np.diff(self.line,axis=0)
        self.ds=np.linalg.norm(self.delta,axis=1)
        if not len(self.ds):raise ValueError('Empty route')
        self.scale=np.r_[0,np.cumsum(self.ds)]
        self.s=0.

    def at(self,s):
        return np.array([np.interp(s,self.scale,q)for q in self.line.T])

    def project(self,p):
        p=p[:2]
        rel=p-self.line[:-1]
        alpha=np.clip((rel*self.delta).sum(1)/self.ds**2,0.,1.)
        s=self.scale[:-1]+alpha*self.ds
        d=np.linalg.norm(rel-alpha[:,None]*self.delta,axis=1)
        # Do not silently skip loops and return legs.
        possible=(s>self.s-2.0)&(s<self.s+5.)
        if not possible.any():raise RuntimeError('No matching segment')
        where=np.argmin(np.where(possible,d,1e9))
        self.s=max(self.s,s[where])
        return self.s,float(d[where])

class Camera:
    def __init__(self,page,*,sensor=False):
        self.page=page
        self.serial=0
        self.pts=None
        if sensor:
            from Field.sa_capture_clock import camera_script
            page.evaluate(camera_script())
        else:page.evaluate(TRACK.replace('448','896').replace('252','504'))

    def get(self):
        for i in range(32):
            data=self.page.evaluate('(s)=>window.readJourneyFrame(s)',self.serial)
            if data and data['serial']>0:
                self.serial=data['serial']
                if data['age']<168:
                    t=time.perf_counter()-max(0,data['age'])*.001
                    self.pts=(data.get('sensor')or {}).get('media')
                    im=cv2.imdecode(np.frombuffer(base64.b64decode(data['jpeg']),np.uint8),cv2.IMREAD_COLOR)
                    if im is None or im.shape!=(504,896,3):raise ValueError('Bad camera frame')
                    return t,im
            self.page.wait_for_timeout(9)
        raise TimeoutError('No fresh frame')

def control(page,cam,v,path,duration,origin,changes,rows,index,service=None):
    held=set()
    # All observations keep the trip clock. Timers restart on each walk, including after parking.
    start=last=time.perf_counter()
    drive=0
    line=PathLine(path)
    relocks=0
    settle=start
    speed=1.56
    last_release=start
    checkpoint=start;progress=0.
    try:
        while time.perf_counter()-start<duration:
            begin=time.perf_counter()
            t,im=cam.get()
            dt=min(.32,max(0,t-last))
            elapsed_motion=max(0.,(t if 'w'in held else min(t,last_release))-last)
            step=speed*min(.52,elapsed_motion)
            ok=v.update(im,step,turn=drive*dt*math.radians(103))
            if not ok and v.fails==2:
                # The engine keeps walking while an expensive second pass runs.
                if 'w'in held:last_release=time.perf_counter()
                buttons(page,[],held,origin,changes);drive=0
                ok=v.local_step(im,step)or v.rescue(im)
            if ok:last=t
            lag=time.perf_counter()-t
            if ok:
                s,xte=line.project(v.pos)
                if service:service.update(v,s,xte,im)
                bend=abs(angle(longitude(line.at(s+1.35),line.at(s+2.25))-longitude(line.at(s-.40),line.at(s+.60))))
                aim=2.9-limit(bend/.44,0,1)*1.48
                if service and hasattr(service,'lookahead'):aim=service.lookahead(aim,xte)
                angle_to=longitude(v.pos,line.at(s+aim))
                error=angle(angle_to-v.yaw)
                if xte>2.65:return 'off path'
                if math.dist(v.pos[:2],line.line[-1])<1.17 and line.scale[-1]-s<2.:return 'arrived'
                if s-progress>.6:checkpoint=t;progress=s
                elif t-checkpoint>3:return 'no progress'
                e=math.degrees(error)
                # Account for the game frame, lens delay and the time to release the key.
                if drive and e*drive<10.5+lag*118:
                    drive=0;settle=t+.235
                elif not drive and (t>settle or abs(e)>34) and abs(e)>9.7 and lag<.14:
                    drive=1 if e>0 else -1
            if not ok:drive=0
            if time.perf_counter()-last>.34 or lag>.285 or (not ok and v.fails>=2):
                keys=[];drive=0
            else:
                keys=['AltLeft','w']+(['a'if drive>0 else'd']if drive else[])
            if 'w'in held and 'w'not in keys:last_release=time.perf_counter()
            buttons(page,keys,held,origin,changes)
            row=dict(t=scale(t-origin),pose=[*map(scale,v.pos),scale(v.yaw),scale(v.pitch)],drive=drive,lag=scale(lag),**v.last)
            if ok:row.update(s=scale(s),lateral=scale(xte),error=scale(e))
            rows.append(row)
            if drive and ok and abs(e)<24.:
                # A correction on a straight should not stay pressed during map streaming.
                page.wait_for_timeout(59)
                buttons(page,['AltLeft','w'],held,origin,changes)
                settle=time.perf_counter()+.19;drive=0
            if len(rows)%(200 if service else 20)==1 or (not ok and v.fails==1):
                print('follow',row['t'],row['pose'][:2],round(math.degrees(v.yaw),1),row.get('s'),row.get('lateral'),drive,row['points'],row['lag'],flush=True)
            if v.fails>4 or time.perf_counter()-last>1.3:
                if 'w'in held:last_release=time.perf_counter()
                buttons(page,[],held,origin,changes);drive=0
                page.wait_for_timeout(330)
                _,im=cam.get()
                cv2.imwrite(str(NATIVE/'last-loss.png'),im)
                expected=speed*min(1.34,max(0.,last_release-last)+.105)
                turn=next((1 if key=='a'else -1 for ti,key,on in reversed(changes)if key in ('a','d') and ti+origin>last-.62),0)
                if v.local_step(im,expected) or v.after_turn(im,expected,turn) or v.rescue(im):
                    row['how']=v.last.get('recovery')
                    row['stillRecovery']=v.last['duration']
                    checkpoint=last=time.perf_counter()
                    continue
                if service:
                    recovered=service.look(page,cam,v,expected)
                    if recovered:
                        row['localScan']=recovered
                        checkpoint=last=time.perf_counter()
                        continue
                    return 'no fix'
                if index is None or relocks>=3:return 'no fix'
                try:recover,info=Vision.start(index,im)
                except ValueError:return 'no fix'
                if xy(v.pos,recover.pos)>2.25:return 'conflicting fixes'
                v=recover;relocks+=1;checkpoint=last=time.perf_counter()
                row['reseed']=info['total']
                print('relocked',row['t'],row['reseed'],flush=True)
            page.wait_for_timeout(max(1,1000*(.074-(time.perf_counter()-begin))))
        return 'limit'
    finally:buttons(page,[],held,origin,changes)

def trial(name,duration=22,video=True,hour=12,weather=1,materials=None,route=None,bank=None):
    if not re.fullmatch('[a-z0-9-]+',name):raise ValueError(name)
    o,a=preset()
    custom=route is not None
    if not custom:route=read(SOURCE_GAME/'sphere-route.json')
    if custom or (hour,weather)!=(12,1):o.update(scenario('foot',route,hour,weather)[0])
    path=route['legs'][0]['path']
    start=time.perf_counter()
    index=bank or CourseIndex(CLEAN/'native-foot-release/native-focal-bank')
    load=scale(time.perf_counter()-start)
    obs=Observer()
    with run('range',observe=obs,overlay=o,bone=True,materials=materials)as page:
        page.keyboard.press('F8',delay=85)
        page.wait_for_timeout(680)
        cam=Camera(page)
        time0=time.perf_counter()
        _,im=cam.get()
        cv2.imwrite(str(NATIVE/(name+'-start.jpg')),im)
        v,seed=Vision.start(index,im)
        print('start',seed,flush=True)
        seed['load']=load
        seed['fromFirstFrame']=scale(time.perf_counter()-time0)
        changes=[];rows=[]
        with record(page,name if video else None):
            start=time.perf_counter()
            reason=control(page,cam,v,path,duration,start,changes,rows,index)
            page.wait_for_timeout(670)
            end=time.perf_counter()
        data=dict(terrain=materials.report if materials is not None else None,reason=reason,elapsed=scale(end-start),light=[hour,weather],seed=seed,keys=changes,
                  path=path,rows=rows,status=status(page),**obs.export(start))
        write(NATIVE/(name+'.json'),data)
        print('end',reason,len(rows),rows[-1:]if rows else '-',flush=True)
if __name__=='__main__':trial(sys.argv[1],float(sys.argv[2]),'--skip-film' not in sys.argv)
