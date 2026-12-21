"""Visual scooter odometry. Neither encoder data nor ground truth speed enter tracking."""
from Field.sa_vision import *
from Field.stereo import partial_scene
from Field.sa_session import NATIVE
from Field.sa_inputs import SOURCE_GAME
from Field.arc import Arc
from Field.sa_sensor import interval

TILT=math.radians(-10.)
def predicted(speed,dt,keys):
    # Prior estimated from the throttle and brake calibration, m/s.
    if 's'in keys:return max(-1.5,speed-dt*(28. if speed>1.5 else 5.))
    if 'w'in keys:return min(18.,speed+dt*(8.25 if speed<7.7 else 4.1-.24*(speed-8)))
    return math.copysign(max(0.,abs(speed)-dt*(1.55+.009*speed**2)),speed)

def rotation_delta(prev,image,field):
    # The upper field is least affected by the mirrors and the road moving under the rider.
    if prev is None:return
    g=cv2.goodFeaturesToTrack(prev,170,.006,6,blockSize=5)
    if g is None or len(g)<10:return
    kw=dict(winSize=(17,17),maxLevel=3,criteria=(3,14,.035))
    uv,v,e=cv2.calcOpticalFlowPyrLK(prev,image,g,None,**kw)
    back,b,_=cv2.calcOpticalFlowPyrLK(image,prev,uv,None,**kw)
    ok=(v[:,0]>0)&(b[:,0]>0)&(e[:,0]<32)&(np.linalg.norm(back-g,axis=2)[:,0]<1.)
    if ok.sum()<10:return
    f=240./math.tan(math.radians(.5*field))
    def az(a):
        u,w=a[ok,0].T
        return np.arctan2(u-239.5,f*math.cos(TILT)+(w-134.5)*math.sin(TILT))
    delta=az(uv)-az(g)
    centre=float(np.median(delta))
    if (np.abs(delta-centre)<.034).sum()>=max(8,.46*len(delta))and abs(centre)<.55:return centre

class Rider:
    def __init__(self,scene,eye,yaw):
        self.scene=scene;self.eye=np.array(eye,dtype=float);self.yaw=yaw
        self.pitch=TILT;self.speed=0.;self.rot=0.;self.prev=None;self.time=None
        self.ground_frame=None
        self.light_frame=None
        self.pts=self.accepted_pts=None
        self.prefer_wide=False
        self.slope=0.
        self.strips=getattr(self,'strips',None)
        self.recent=[]
        self.fail=0;self.tries=0;self.last={};self.delta=0.;self.qtime=None;self.raw=None;self.yaw_step=0.
    def update(self,im,t,keys,periphery=None,*,media=None):
        start=time.perf_counter()
        g=sensor_gray(im)
        self.tries+=1
        dt=interval(t,self.time,media,self.accepted_pts,.55)
        tick=interval(t,self.qtime,media,self.pts,.35)
        self.pts=media
        self.qtime=t
        before=self.speed
        self.speed=predicted(before,tick,keys)
        if self.strips is not None:self.speed=self.strips.coast(self.speed,tick,keys,self.slope,before)
        self.delta+=tick*(self.speed+before)*.5
        drive=1 if 'a'in keys else -1 if 'd'in keys else 0
        movement=None
        lamp=None
        if periphery is not None:
            frame,field=periphery
            current=expose(cv2.resize(gray(frame),(480,270),interpolation=cv2.INTER_AREA)[:180])
            if hasattr(self.strips,'lights') and self.strips.dark(frame):
                self.light_frame,lamp=self.strips.lights(self.light_frame,frame,field)
            else:self.light_frame=None
            if lamp and .0<tick<.21 and abs(lamp['radians'])<.062+2.55*tick:
                movement=lamp['radians']
            else:
                lamp=None
                movement=rotation_delta(self.raw,current,field)
            self.raw=current
        if movement is None and self.prev is not None:movement=angular_motion(self.prev,g)
        self.prev=g
        if movement is None or abs(movement)>.54:movement=(self.rot+.22*drive)*tick
        metric=None
        step=tick*(self.speed+before)*.5
        if (periphery is not None and hasattr(self.strips,'advance') and self.time is not None
                and self.fail<2 and .0<dt<.245):
            self.ground_frame,metric=self.strips.advance(self.ground_frame,periphery[0],periphery[1],movement,self.slope,step,tick)
            if metric:
                # The last camera interval can contain more or fewer physical
                # steps than the wall clock suggests. A proposal must still
                # pass the usual independent map checks before it can steer.
                self.delta+=metric['metres']-step
                if not lamp:movement=metric['radians']
        else:self.ground_frame=None
        self.yaw_step+=movement
        turn=self.yaw_step
        p=self.eye+bearing(self.yaw+turn*.5)*self.delta
        h=angle(self.yaw+turn)
        peripheral=bool(periphery is not None and (self.prefer_wide or abs(movement)>.045 or abs(self.rot)>.46 or self.fail))
        def correct(e,h,q,w):
            if peripheral:
                frame,field=periphery
                r=alignment(self.scene,frame,e,h,q,272 if w==256 else 344,field=field)
            else:r=alignment(self.scene,im,e,h,q,w)
            if not r or r['inliers']<23 or r['ratio']<.41 or r['residual']>1.12:return
            v=np.asarray(r['shift'])
            if np.linalg.norm(v[:3])>1.2 or abs(v[2])>.25 or abs(v[3])>.128 or abs(v[4])>.045:return
            return e+v[:3],angle(h+v[3]),q+v[4],r
        def match(e,h,*,altitude=None,insist=False):
            item=correct(e,h,TILT,256)
            if not item:return
            x,az,b,r=item
            if abs(b-TILT)>.022:return
            if r['ratio']<.69 or r['residual']>.5 or insist or self.fail or np.linalg.norm(x-p)>.28 or (abs(turn)>.052 and r['ratio']<.88):
                item=correct(x,az,b,320)
                if not item:return
                x,az,b,r=item
                if r['inliers']<40 or r['ratio']<.60 or r['residual']>.7 or np.linalg.norm(r['shift'][:3])>.24:return
            if insist and (r['ratio']<.77 or r['residual']>.52 or r['inliers']<64 or r['sectors']<2):return
            center=p if altitude is None else np.r_[p[:2],altitude]
            if abs(b-TILT)>.019 or np.linalg.norm(x-center)>.76+dt or abs(x[2]-center[2])>.20+dt*.50:return
            return x,az,b,r
        wide=False
        best=None
        used=False
        measured=None
        if self.strips is not None and dt<.30 and self.slope<-.035:
            from Field.sa_carriage import downhill
            measured=downhill(self.scene,self.eye,p,h,self.slope)
        elif self.strips is not None and dt<.27 and self.slope>.045 and self.delta>0.:
            from Field.sa_carriage import uphill
            measured=uphill(self.scene,self.eye,p,h,self.slope)
        prediction=p if measured is None else measured
        height=prediction[2]if measured is not None else None
        def surface():
            origin=prediction
            if measured is None and abs(self.slope)>=.065:
                origin=self.strips.grade_seed(self.scene,self.eye,p,self.slope)
                if origin is None:return
            item=self.strips.estimate(self.scene,periphery[0],origin,h,periphery[1],grade=self.slope)
            if item and origin is not p:
                item[-1]['strip']['rise']=scale(origin[2]-p[2])
            return item
        # A tiling road surface can repeat several metres away. Never use it to start,
        # reacquire a lost track or jump forward after a delay.
        available=(self.strips is not None and periphery is not None
                   and self.time is not None and 0.<dt<.245 and abs(self.delta)<1.76
                   and self.fail<3 and abs(turn)<.09 and abs(self.slope)<.24)
        junction=(periphery is not None and hasattr(self.strips,'junction') and self.time is not None
                  and .0<dt<.29 and self.fail<3 and abs(self.delta)<1.94 and abs(turn)<.32
                  and abs(self.slope)<.065 and self.strips.dark(periphery[0]))
        if junction:
            used=True
            movement_check=(self.delta,tick,before,bool({'s','Space'}&set(keys)))if not self.fail and media is not None else None
            best=self.strips.junction(self.scene,periphery[0],prediction,h,periphery[1],self.slope,available,start,
                                      motion=movement_check)
            if best:peripheral=True
        elif available and self.strips.dark(periphery[0]):
            used=True
            best=surface()
        if (best is None and periphery is not None and hasattr(self.strips,'bend')
            and self.time is not None and 0.<dt<.32 and self.fail<3 and abs(self.delta)<2.35
            and abs(turn)<.34 and self.strips.dark(periphery[0]) and time.perf_counter()-start<.077):
            best=self.strips.bend(self.scene,periphery[0],prediction,h,periphery[1])
            if best:peripheral=True
        if best is None and (not junction or time.perf_counter()-start<.065):
            best=match(prediction,h,altitude=height)
        if best is None and periphery is not None and time.perf_counter()-start<.054:
            peripheral=not peripheral
            best=match(prediction,h,altitude=height)
        incline=False
        if best is None and dt<.30 and abs(self.slope)>.08 and time.perf_counter()-start<.066:
            # Infer vertical motion exclusively from recent visually accepted eye positions.
            # Test a shorter uphill / longer downhill step before searching rotation peaks.
            travel=self.delta*limit(1.-1.16*self.slope,.74,1.20)
            seed=self.eye+bearing(self.yaw+turn*.5)*travel
            seed[2]+=self.slope*travel
            peripheral=False
            best=match(seed,h,altitude=seed[2],insist=True)
            if not best and self.fail and time.perf_counter()-start<.073:
                direction=self.yaw+limit(self.rot*dt,-.49,.49)
                offset=.60*angle(direction-h)
                best=match(seed,angle(h+offset),altitude=seed[2],insist=True)
            incline=bool(best)
        if best is None and available and not used and time.perf_counter()-start<.058:
            best=surface()
        if best is None and self.fail and time.perf_counter()-start<.054:
            wide=True
            for az,strength in cylinder(self.scene,im,p,h,TILT,span=32)[:2]:
                if abs(angle(az-h))>.23:continue
                best=match(p,az)
                if best or time.perf_counter()-start>.069:break
        if best:
            x,az,b,r=best
            if dt>.026:
                err=angle(az-self.yaw)
                net=float((x-p)@bearing(self.yaw+.5*err))
                if metric:net+=metric['metres']-step
                dv=net/dt
                self.speed=limit(self.speed+.33*limit(dv,-4.,4.),-2.,18.)
                self.rot=limit(.50*self.rot+.5*err/dt,-2.1,2.1)
            self.recent=[(when,u)for when,u in self.recent if t-when<=.85]
            run=[]
            for when,u in self.recent:
                segment=x-u
                base=segment@bearing(az)
                if base>1.3 and abs(segment[2])<base*.35:
                    run.append(segment[2]/base)
            if len(run)>=2:self.slope=limit(float(np.median(run)),-.245,.245)
            elif not run and len(self.recent)<2:self.slope=0.
            self.recent.append((t,x.copy()))
            self.accepted_pts=media
            self.eye=x;self.yaw=az;self.prev=g;self.pitch=b;self.time=t;self.delta=0.;self.fail=0;self.yaw_step=0.
        else:self.fail+=1;r=None
        self.last=dict(t=scale(t),accepted=bool(best),eye=[*map(scale,self.eye)],yaw=scale(self.yaw),
            pitch=scale(self.pitch),speed=scale(self.speed),turn=scale(self.rot),fail=self.fail,wide=wide,incline=incline,slope=scale(self.slope),periphery=peripheral,flow=scale(movement),
            inliers=r['inliers']if r else 0,ratio=r['ratio']if r else 0,processing=scale(time.perf_counter()-start))
        if media is not None:self.last.update(media=round(media,6),interval=scale(tick))
        if measured is not None:self.last['terrainStep']=scale(measured[2]-p[2])
        if metric:self.last['pavementFlow']=metric
        if lamp:self.last['lights']=lamp
        if r and 'strip' in r:self.last.update(strip=r['strip'])
        if r and 'bend'in r:self.last['bendMatch']=r['bend']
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
