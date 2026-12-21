"""Visual scooter odometry. Neither encoder data nor ground truth speed enter tracking."""
from Field.sa_vision import *
from Field.stereo import partial_scene
from Field.sa_session import NATIVE
from Field.sa_inputs import SOURCE_GAME
from Field.arc import Arc

TILT=math.radians(-10.)
def predicted(speed,dt,keys):
    # Prior estimated from the throttle and brake calibration, m/s.
    if 's'in keys:return max(-1.5,speed-dt*(28. if speed>1.5 else 5.))
    if 'w'in keys:return min(18.,speed+dt*(8.25 if speed<7.7 else 4.1-.24*(speed-8)))
    return math.copysign(max(0.,abs(speed)-dt*(1.55+.009*speed**2)),speed)

class Rider:
    def __init__(self,scene,eye,yaw):
        self.scene=scene;self.eye=np.array(eye,dtype=float);self.yaw=yaw
        self.pitch=TILT;self.speed=0.;self.rot=0.;self.prev=None;self.time=None
        self.fail=0;self.tries=0;self.last={};self.delta=0.;self.qtime=None
    def update(self,im,t,keys):
        start=time.perf_counter()
        g=sensor_gray(im)
        self.tries+=1
        dt=0. if self.time is None else min(.55,max(0.,t-self.time))
        tick=0. if self.qtime is None else min(.35,max(0.,t-self.qtime))
        self.qtime=t
        before=self.speed
        self.speed=predicted(before,tick,keys)
        self.delta+=tick*(self.speed+before)*.5
        drive=1 if 'a'in keys else -1 if 'd'in keys else 0
        turn=angular_motion(self.prev,g)if self.prev is not None else None
        if turn is None or abs(turn)>.54:turn=(self.rot+.2*drive)*dt
        p=self.eye+bearing(self.yaw+turn*.5)*self.delta
        h=angle(self.yaw+turn)
        def correct(e,h,q,w):
            r=alignment(self.scene,im,e,h,q,w)
            if not r or r['inliers']<23 or r['ratio']<.41 or r['residual']>1.12:return
            v=np.asarray(r['shift'])
            if np.linalg.norm(v[:3])>1.2 or abs(v[2])>.25 or abs(v[3])>.128 or abs(v[4])>.045:return
            return e+v[:3],angle(h+v[3]),q+v[4],r
        def match(e,h):
            item=correct(e,h,TILT,256)
            if not item:return
            x,az,b,r=item
            if abs(b-TILT)>.022:return
            if r['ratio']<.69 or r['residual']>.5 or self.fail or np.linalg.norm(x-p)>.28 or abs(turn)>.052:
                item=correct(x,az,b,320)
                if not item:return
                x,az,b,r=item
                if r['inliers']<40 or r['ratio']<.60 or r['residual']>.7 or np.linalg.norm(r['shift'][:3])>.24:return
            if abs(b-TILT)>.019 or np.linalg.norm(x-p)>.76+dt or abs(x[2]-p[2])>.20+dt*.50:return
            return x,az,b,r
        wide=False
        best=match(p,h)
        if best is None and (abs(turn)>.008 or self.fail):
            h2=angle(self.yaw+self.rot*dt)
            if abs(angle(h2-h))>.004:best=match(p,h2)
        if best is None and self.fail>0:
            wide=True
            for az,strength in cylinder(self.scene,im,p,h,TILT,span=31)[:2]:
                if abs(angle(az-h))>.19:continue
                best=match(p,az)
                if best:break
        if best:
            x,az,b,r=best
            if dt>.026:
                err=angle(az-self.yaw)
                dv=float((x-p)@bearing(self.yaw+.5*err))/dt
                self.speed=limit(self.speed+.33*limit(dv,-4.,4.),-2.,18.)
                self.rot=limit(.50*self.rot+.5*err/dt,-2.1,2.1)
            self.eye=x;self.yaw=az;self.prev=g;self.pitch=b;self.time=t;self.delta=0.;self.fail=0
        else:self.fail+=1;r=None
        self.last=dict(t=scale(t),accepted=bool(best),eye=[*map(scale,self.eye)],yaw=scale(self.yaw),
            pitch=scale(self.pitch),speed=scale(self.speed),turn=scale(self.rot),fail=self.fail,wide=wide,
            inliers=r['inliers']if r else 0,ratio=r['ratio']if r else 0,processing=scale(time.perf_counter()-start))
        return bool(best)

def evaluate(rows,tr):
    s=np.array([p for p in tr if p[11]==1 and p[12]==1])
    good=[p for p in rows if p['accepted']and s[0,0]<=p['t']<=s[-1,0]]
    if not good:return dict(valid=0,samples=len(rows))
    t=np.array([p['t']for p in good])
    expected=np.stack([np.interp(t,s[:,0],z)for z in s[:,13:15].T],axis=1)
    target=np.interp(t,s[:,0],np.unwrap(np.arctan2(s[:,17],s[:,16])))
    d=np.linalg.norm(np.asarray([p['eye'][:2]for p in good])-expected,axis=1)
    q=np.array([p['yaw']for p in good])-target
    y=abs(np.degrees(np.arctan2(np.sin(q),np.cos(q))))
    return dict(valid=len(t),samples=len(rows),error=stats(d),heading=stats(y),
        longestMiss=max(p['fail']for p in rows),gaps=stats(np.diff(t)),processing=stats([p['processing']for p in rows]))

def replay():
    name='native-seat-bone2'
    data=read(NATIVE/(name+'.json'))
    a=Arc(read(SOURCE_GAME/'sphere-route.json')['legs'][1]['path'])
    xyz=np.array(a.p[0])+[0.,0.,1.5]
    v=Rider(partial_scene(xyz),xyz,a.heading(0.,2.))
    c=cv2.VideoCapture(str(NATIVE/(name+'.webm')))
    t=0.;rows=[];keys=set();i=0
    while c.grab():
        ms=c.get(cv2.CAP_PROP_POS_MSEC)*.001
        if ms<8.63 or ms<t+.053:continue
        t=ms
        while i<len(data['keys'])and data['keys'][i][0]<=t:
            _,k,down=data['keys'][i];i+=1
            if down:keys.add(k)
            else:keys.discard(k)
        ok,img=c.retrieve();img=cv2.resize(img,(896,504),interpolation=cv2.INTER_AREA)
        v.update(img,t,keys);rows.append(v.last)
        if len(rows)%6==0 or v.fail==1:print(t,round(v.speed,1),round(v.eye[0],2),v.last['inliers'],v.fail,flush=True)
        if v.fail>=5:break
    c.release()
    metrics=evaluate(rows,data['skeleton'])
    write(NATIVE/'seat-replay.json',dict(rows=rows,metrics=metrics))
    save('sa-seat-replay',dict(metrics=metrics,clip=digest(NATIVE/(name+'.webm')),
         notes='Calibration sequence. The scheduled input and the declared parking pose are known. Relative to the withheld eye path on this recording only.'))
    print(metrics,flush=True)
if __name__=='__main__':replay()
