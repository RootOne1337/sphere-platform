"""Visual control on a closed course. The simulation owns the scooter and both seat transitions."""
from Field.sa_long import *
from Field.sa_bike import Rider,evaluate,TILT
from Field.sa_trial import record,buttons
from Field.sa_places import Places,fixtures
from Field.sa_vision import alignment,valid,cylinder
from Field.sa_seat import film
from Field.outer import inspect as paint_inspection,observe as survey_road,road_nav

def course(label,start,dist):
    if label=='original':
        route=read(SOURCE_GAME/'sphere-route.json')
        line=Arc(route['legs'][1]['path'])
    else:
        if label not in ('outer-long','outer-city'):raise ValueError(label)
        # Discard the simulator's trajectory. Only the planned centre of the directed lane enters.
        line=Arc(np.load(RUNS/(label+'.npz'),allow_pickle=False)['path'])
        route=read(SOURCE_GAME/'sphere-route.json')
    if start<0 or dist<25 or start+dist>line.total:raise ValueError('Insufficient road')
    ride=Arc([line.at(q)for q in np.linspace(start,start+dist,math.ceil(dist/.88)+1)])
    bike=np.array(ride.p[0]);heading=ride.heading(0.,2.)
    ahead=bearing(heading);side=bearing(heading+math.pi/2)
    foot=(bike-8.7*ahead+.74*side).tolist()
    end=(np.array(ride.p[-1])+bearing(ride.heading(ride.total)+.45)*6.).tolist()
    paths=[[foot,bike.tolist()],ride.p,[ride.p[-1],end]]
    route.update(start=foot,vehicle=bike.tolist(),end=end)
    for leg,q in zip(route['legs'],paths):leg.update(path=q,length=length(q))
    return route,ride

def curvature(line,s):
    lo=limit(s-1.55,0.,line.total);hi=limit(s+1.55,0.,line.total)
    if hi-lo<1.6:return 0.
    return angle(line.heading(hi,1.35)-line.heading(lo,1.35))/(hi-lo)

def corner(line,s,speed):
    # Check the curve itself, including at the exit where the chord can already look straight.
    rates=[curvature(line,s+d)for d in (-1.,1.,3.,5.,7.,9.)]
    sharp=max(rates,key=abs)
    near=max(rates[0:4],key=abs)
    cap=math.sqrt(3.0/max(.022,abs(sharp)))
    return sharp,near,limit(cap,3.3,7.7)

def command(page,cam,v,line,name,rows,origin,changes,limit_s):
    # A full collection visits the complete trajectory, observations, scene and
    # driver bindings. Do it at rest and defer only generation two during the ride.
    # Young-object collection and all normal refcount releases stay enabled.
    import gc
    thresholds=gc.get_threshold()
    initial=gc.collect()
    gc.set_threshold(*thresholds[:2],2**30)
    stats=gc.get_stats()
    try:
        return _ride(page,cam,v,line,name,rows,origin,changes,limit_s)
    finally:
        gc.set_threshold(*thresholds)
        if rows:
            rows[0]['collectedAtRest']=initial
            rows[0]['collectionCounts']=[b['collections']-a['collections']for a,b in zip(stats,gc.get_stats())]

def recovery_permitted(history,metres):
    # Do not keep attempting to restart on the same patch. Stops far back on
    # another part of a long journey cannot certify or veto this observation.
    if not math.isfinite(metres)or metres<0:return False
    if history and metres-history[-1]<12.:return False
    if len(history)>=3 and metres-history[-3]<=250.:return False
    return True

def recovery_note(history,metres):
    return dict(metres=scale(metres),previous=len(history),
                recent=sum(1 for prev in history if metres-prev<=250.))

def _ride(page,cam,v,line,name,rows,origin,changes,limit_s):
    # The lane is measured in world coordinates. Visual pose drives all steering and speed changes.
    held=set();s=0.;last=time.perf_counter();progress=0.;driving=0;free=origin;stopped=None
    started=time.perf_counter();next_image=0.;count=0
    from collections import deque
    recent=deque(maxlen=13)
    pace=None
    if hasattr(getattr(v,'strips',None),'junction'):
        from Field.sa_visibility_speed import Pace
        pace=Pace()
    recovery=[];archive=[]
    turn_until=-math.inf;bend_until=-math.inf
    loader=None
    if line.total>320 and not hasattr(v.scene,'corridor'):
        loader=Tracker(dict(eye=v.eye.tolist(),heading=v.yaw,pitch=v.pitch),v.scene)
        loader.profile=line
    try:
        while time.perf_counter()-started<limit_s:
            step=time.perf_counter()
            t,im=cam.get();dt=t-origin
            recent.append(im)
            frame=getattr(cam,"observed",None)
            if pace is None:ok=v.update(im,dt,held,frame)
            else:
                media=getattr(getattr(cam,'raw',None),'pts',None)
                ok=v.update(im,dt,held,frame,media=media)
            now=time.perf_counter()
            lag=now-t
            row=dict(**v.last,lag=scale(lag));rows.append(row)
            if pace is not None:pace.observe(row,frame is not None and v.strips.dark(frame[0]),lag)
            keys=[]
            if not ok:
                driving=0
                if getattr(cam,'damping',None):cam.damping.flush()
                if v.fail>=5:
                    row['recoveryAt']=recovery_note(recovery,s)
                    if not recovery_permitted(recovery,s):return 'repeated loss'
                    from Field.sa_recover import relock
                    row['inspection']=[]
                    log=relock(page,cam,v,line,s,held,origin,changes,row['inspection'],archive)
                    if not log:
                        if row['inspection']and row['inspection'][-1].get('state')=='unsafe restart':
                            return 'unsafe restart'
                        return 'lost camera'
                    row['recovered']=log;recovery.append(s)
                    last=free=time.perf_counter();progress=s;stopped=None
                    print('restored',log,flush=True)
                    if log.get('terminal'):
                        # No throttle here. The transfer controller still takes
                        # another standstill image before allowing a dismount.
                        return 'arrived'
                    continue
                if v.fail>=2:
                    from Field.sa_recover import needs_brake
                    if v.speed>3:keys.append('s')
                    if needs_brake(v,line,s):keys.append('Space')
            else:
                pos=v.eye-.16*bearing(v.yaw)
                d,q,lateral=line.project(pos,near=s,back=2.,ahead=max(6.,v.speed*.45))
                s=max(s,q)
                if loader:
                    loader.metres=s;loader.refresh(v.eye);v.scene=loader.scene
                remain=line.total-s
                if s-progress>.52:last=t;progress=s
                speed=max(0.,v.speed)
                sharp,near,curve_limit=corner(line,s,speed)
                tight=bool(abs(near)>.105)
                # Allow steering and lean to unwind before accelerating. Apex detection
                # is based on the lane, release depends on the measured yaw rate.
                if tight:turn_until=s+9.
                recover=s<turn_until and not tight
                # A shallow curve can still require more angular velocity than one short
                # pulse per 290 ms can produce. Keep its tail in the speed envelope.
                bend=not tight and not recover and abs(near)>.035
                if bend:bend_until=s+5.5
                tail=s<bend_until and not tight and not recover
                look=limit(2.6+speed*.49,3.,8.)
                if tight:look=limit(1.95+speed*.48,3.3,4.35)
                turn=abs(angle(line.heading(s+look+4.,3.5)-line.heading(s,3.)))
                aim=longitude(pos,line.at(s+look))
                e=angle(aim-v.yaw)
                target=min(curve_limit,limit(7.7-turn*6.,4.4,7.7))
                if recover:target=min(target,4.35+(s-turn_until+9.)*.18)
                if tail:target=min(target,5.25+.21*max(0.,s-bend_until+5.5))
                tangent=angle(line.heading(s+1.,2.)-v.yaw)
                if abs(tangent)>.156 or abs(lateral)>.65:
                    target=min(target,4.38)
                if abs(v.rot)>.68:target=min(target,4.18)
                grade=(line.at(s+7.)[2]-line.at(s-3.)[2])*.1
                # Downhill coast outlasts the level-ground brake fit. Limit speed before
                # a long run-out leaves the small visual search neighbourhood.
                if grade<-.028:target=min(target,max(4.5,6.65+26.*grade))
                if pace is not None:target=pace.request(row,target,near,v.rot)
                desire=min(target,math.sqrt(max(0.,17.*(remain-.70))))
                anticipate=e-v.rot*(.25+lag)
                row.update(s=scale(s),lateral=scale(lateral),course=scale(e),aim=scale(aim),target=scale(desire),
                           peak=scale(sharp),near=scale(near),tight=tight,recover=recover,bend=bend,tail=tail,grade=scale(grade),tangent=scale(tangent),look=scale(look))
                if d>2.32:return 'off lane'
                if t-last>3.5 and remain>1.8:return 'no progress'
                if lag>.25:
                    buttons(page,[],held,origin,changes)
                    if lag>.65:return 'stale frame'
                    continue
                if remain<1.38 and speed<1.68:
                    if stopped is None:stopped=t
                    if t-stopped>.62:return 'arrived'
                else:
                    stopped=None
                    if speed>desire+1.6 or (speed>2.0 and remain<.87+speed**2/37.+speed*(.073+lag)):
                        keys.append('s')
                    elif speed<desire-.25 and remain>1.3:keys.append('w')
                    if remain>1.7 and speed>1.1:
                        correction=None
                        damper=getattr(cam,'damping',None)
                        if damper and 2.8<=speed<=10.:
                            follow=angle(line.heading(s+look,2.4)-line.heading(s,2.4))
                            correction=damper.steer(dt,time.perf_counter()-t,speed,v.rot,e,follow,
                                                   tangent,lateral,changes,row)
                        if correction is not None:
                            driving=correction
                            if driving:keys.append('a'if driving>0 else'd')
                            free=t+.08
                        elif tight or recover:
                            # A 4 m radius needs sustained steering. The straight-line pulse
                            # limiter previously capped the response near 12 degrees per second.
                            follow=angle(line.heading(s+look,2.4)-line.heading(s,2.4))
                            delta=e-v.rot*((.275 if abs(follow)<.25 else .205)+lag)
                            row['steerPredict']=scale(delta)
                            # Do not pulse-limit a sustained correction after the apex. A slow
                            # damped yaw response can otherwise last through the entire exit.
                            behind=abs(delta)>.175 and abs(tangent)>.12 and delta*tangent>0.
                            if (tight or behind or t>=free) and abs(delta)>.060 and delta*e>0:
                                driving=1 if delta>0 else -1
                                keys.append('a'if driving>0 else'd')
                                free=t+(.14 if tight else .23)
                                row['sustained']=bool(behind)
                            else:driving=0
                        elif (bend or abs(tangent)>.14 or abs(lateral)>.68) and abs(anticipate)>.048 and anticipate*e>0.:
                            if t>=free or abs(anticipate)>.104:
                                driving=1 if anticipate>0. else -1
                                keys.append('a'if driving>0 else'd')
                                free=t+.166
                            else:driving=0
                        elif t>free and abs(anticipate)>.047 and e*anticipate>0.:
                            driving=1 if anticipate>0 else -1
                            keys.append('a'if driving>0 else'd')
                            free=t+.29
                        else:driving=0
                if s>=next_image:
                    cv2.imwrite(str(NATIVE/f'{name}-road-{count%4}.jpg'),im,[cv2.IMWRITE_JPEG_QUALITY,90])
                    count+=1;next_image=s+31.
            send=time.perf_counter()
            if send-t>.21 and ok:keys=[]
            buttons(page,keys,held,origin,changes)
            row.update(sent=scale(send-origin),inputWait=scale(time.perf_counter()-send))
            if len(rows)%34==1 or not ok:
                print('bike',scale(dt),row.get('s'),row.get('lateral'),round(math.degrees(v.yaw),2),round(v.speed,2),v.last['inliers'],''.join(keys),flush=True)
            page.wait_for_timeout(max(1,1000*(.071-(time.perf_counter()-step))))
        return 'limit'
    finally:
        buttons(page,[],held,origin,changes)
        if loader:loader.close()
        if archive:
            np.savez(NATIVE/f'{name}-rest.npz',**{f'v{j}':cv2.imencode('.png',im,[cv2.IMWRITE_PNG_COMPRESSION,1])[1]for j,im in enumerate(archive)})
        if rows and (not rows[-1]['accepted']or abs(rows[-1].get('lateral',0.))>1.8):
            np.savez(NATIVE/f'{name}-lost.npz',**{f'v{j}':cv2.imencode('.png',im,[cv2.IMWRITE_PNG_COMPRESSION,1])[1]for j,im in enumerate(recent)})

def traverse(page,cam,foot,ride,route,name,video):
    origin=time.perf_counter();changes=[];walk=[];rows=[]
    data=dict(foot=walk,rows=rows,keys=changes)
    def finish(result):
        data.update(reason=result,duration=scale(time.perf_counter()-origin))
        return data,origin
    with record(page,name if video else None):
        result=control(page,cam,foot,route['legs'][0]['path'],14,origin,changes,walk,None)
        if result!='arrived':return finish('walk '+result)
        page.wait_for_timeout(485)
        print('at scooter',foot.pos,flush=True)
        page.keyboard.press('f',delay=121)
        page.wait_for_timeout(3460)
        data['transition']=scale(time.perf_counter()-origin)
        # The parked scooter and direction are declared destinations. The player and vehicle state are unknown.
        expected=np.array(ride.p[0])+[0.,0.,1.5]
        v=Rider(foot.scene,expected,ride.heading(0.,2.))
        for _ in range(3):
            t,im=cam.get()
            directions=cylinder(foot.scene,im,expected,ride.heading(0.,2.),TILT,span=124)
            if directions[0][1]>.11:v=Rider(foot.scene,expected,directions[0][0])
            if v.update(im,t-origin,set()) and v.last['inliers']>55 and v.last['ratio']>.68:break
        else:
            cv2.imwrite(str(NATIVE/f'{name}-seat.jpg'),im)
            return finish('seat unconfirmed')
        data['firstSeat']=v.last
        result=command(page,cam,v,ride,name,rows,origin,changes,ride.total/3.5+22.)
        page.wait_for_timeout(500)
        return finish(result)

def grade(data):
    ride=Arc(data['path'])
    s=np.asarray([q for q in data['skeleton']if q[0]>=0])
    x=s[(s[:,11]==1)&(s[:,0]>data.get('transition',1e9))]
    seen=np.asarray([q for q in data['body']if q[0]>=data.get('transition',1e9)+.36])
    begin=data['seed']
    out=dict(reason=data['reason'],label=data['label'],start=data['start'],planned=scale(ride.total),approach=begin['fromFirstFrame'],
        seconds=data['duration'],arrived=False,observations=len(x),updates=len(data['rows']),health=data['body'][-1][6])
    if len(x)<6:return out
    a=x[:,2:4];d=np.linalg.norm(np.diff(a,axis=0),axis=1);dist=np.r_[0,np.cumsum(d)]
    speed=np.gradient(dist)/np.gradient(x[:,1]).clip(1.)*1000
    speed=np.convolve(speed,np.ones(7)/7,'same')
    seated=bool(len(seen)and np.all(seen[:,7:9]==[1,462])and x[:,12].all())
    q=0.;lat=[];along=[]
    for p in a:
        offset,next_s,_=ride.project(p,near=q,back=2.,ahead=3.5)
        q=max(next_s,q);lat.append(offset);along.append(q)
    pose=evaluate(data['rows'],s)
    complete=bool(seated and data['reason']=='arrived'and xy(a[-1],ride.p[-1])<2.1 and q>ride.total-2.1 and speed[-1]<.50)
    out.update(seated=seated,travel=scale(dist[-1]),endpoint=scale(xy(a[-1],ride.p[-1])),crossTrack=stats(lat),
        speed=stats(speed),endSpeed=scale(speed[-1]),furthest=scale(q),arrived=complete,vision=pose,
        steer=sum(k in ('a','d') and down for _,k,down in data['keys']),plannedTurns=ride.turns())
    if data['label']!='original':
        from Field.sa_roads import audit
        with road_nav() as nav:road,survey=audit(data,nav)
        # Actor centre approximates the bike centre here. The camera is not the chassis.
        trace=np.zeros((len(x),8));trace[:,1:3]=a;trace[:,4]=x[:,8];trace[:,7]=dist
        from Field.sa_passage import Passage
        from Field.axis_audit import Axis
        ref=Arc(road['road'])
        out['paint']=paint_inspection(trace,ref,road['sections'],survey,projector=Passage(Axis(ref),a))
    return out

def trial(name,label='outer-long',start=0.,metres=90.,video=False):
    if not re.fullmatch('[a-z0-9-]+',name)or any((NATIVE/f'{name}.{ext}').exists()for ext in ('json','webm')):raise ValueError(name)
    route,line=course(label,start,metres)
    setup=preset()[0]
    setup.update(scenario('rider',route,12,1,traffic_test=True)[0])
    bank=Places(np.vstack([fixtures(),route['start']]))
    obs=Observer()
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground())as page:
        page.keyboard.press('F8',delay=72);page.wait_for_timeout(705)
        cam=Camera(page);cam.get()
        measured=locate(bank,page,cam,name)
        if not measured:raise ValueError('Cannot locate starting point')
        foot,_,seed=measured
        if line.total<=320:
            from Field.ray_bank import sc
            a=np.asarray(line.p);lo=a.min(0);hi=a.max(0)
            foot.scene=sc.Scene((lo[0]-18.,hi[0]+18.,lo[1]-18.,hi[1]+18.),REV,texture_limit=256)
        data,origin=traverse(page,cam,foot,line,route,name,video)
        data.update(label=label,start=start,path=line.p,seed=seed,**obs.export(origin))
        write(NATIVE/(name+'.json'),data)
    report=grade(data)
    if video:report.update(video=film(NATIVE/(name+'.webm')))
    save('sa-'+name,report)
    print('ride result',name,data['reason'],str(report)[:605],flush=True)

if __name__=='__main__':trial(sys.argv[1],sys.argv[2],float(sys.argv[3]),float(sys.argv[4]),'--video'in sys.argv)
