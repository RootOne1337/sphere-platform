"""Confirm a fresh seated camera pose after coasting to a stop. Never advance on odometry alone."""
from Field.sa_bike import Rider,TILT
from Field.sa_vision import *
from Field.sa_trial import buttons

def restart(line,pos,h,s):
    """Do not resume into an excursion before steering becomes effective."""
    forward=bearing(h)
    samples=[line.project(pos+(d-.16)*forward,near=s,back=2.,ahead=5.)
             for d in (0.,.9,1.8,2.45)]
    off=[scale(p[2]) for p in samples]
    distance=max(p[0]for p in samples)
    return dict(lateral=off,maxDistance=scale(distance),safe=bool(
        distance<=2.15 and max(abs(x) for x in off[1:])<1.90 and
        samples[-1][1]-samples[0][1]>min(1.40,.75*(line.total-s))))

def end_stop(line,pos,h,s,progress,elapsed,correction):
    """A confirmed stop at the destination must not request another throttle pulse."""
    if s<line.total-5.8 or line.total-progress>.92:return False
    if elapsed<.15 or correction/elapsed>.32:return False
    contact=pos-.16*bearing(h)
    if xy(contact,line.at(line.total))>1.05:return False
    return bool(abs(angle(h-line.heading(line.total,2.4)))<.48)

def estimate(scene,frame,eye,last_yaw,hint,travel,*,budget=.92,line=None,s=0.,full=None,rest=False):
    start=time.perf_counter();tests=0;best=None
    midpoint=last_yaw+(.96 if rest else .5)*angle(hint-last_yaw)
    # An unconfirmed motion prior only seeds the solve. Include a stationary and a coast hypothesis.
    step=limit(travel,0.,4.)
    distance=[]
    for d in (step,step+.72,.45*step,0.,step+1.55,4.2,2.1,3.35,5.):
        if all(abs(d-q)>.32 for q in distance):distance.append(d)
    alternatives=[];origins=[]
    for d in distance:
        first=eye+d*bearing(midpoint)
        if line is not None:first[2]=line.at(s+d)[2]+1.55
        origins.append(first)
    if line is not None:
        from Field.sa_carriage import parked
        origins=parked(scene,origins,midpoint)
    for d,first in zip(distance,origins):
        headings=cylinder(scene,frame,first,hint,TILT,span=115)
        for h,c in headings[:2]+[(hint,.10),(midpoint,.071),(last_yaw,.06)]:
            if abs(angle(h-last_yaw))>1.47 or c<.045:continue
            point=eye+d*bearing(last_yaw+(.80 if rest else .5)*angle(h-last_yaw))
            point[2]=first[2]
            alternatives.append((c-.008*abs(step-d),h,point))
    for score,heading,first in sorted(alternatives,key=lambda x:-x[0]):
        for broad in ([False,True]if full is not None else [False]):
            if time.perf_counter()-start>budget:return best
            p=first.copy();h=heading;b=TILT;tests+=1
            for w in (288,304,352):
                if broad:r=alignment(scene,full[0],p,h,b,w+64,field=full[1])
                else:r=alignment(scene,frame,p,h,b,w)
                if not r or r['inliers']<27 or r['ratio']<.34:break
                dx=np.array(r['shift'])
                if np.linalg.norm(dx[:3])>1.2 or abs(dx[3])>.13 or abs(dx[4])>.05:break
                p+=dx[:3];h=angle(h+dx[3]);b+=dx[4]
                if abs(p[2]-first[2])>.32 or abs(b-TILT)>.024 or xy(p,eye)>5.75:break
                if w==352 and valid(r,True)and r['sectors']>=3 and np.linalg.norm(dx[:3])<.075 and abs(b-TILT)<.012:
                    return p,h,dict(inliers=r['inliers'],ratio=r['ratio'],residual=r['residual'],tried=tests,
                                periphery=broad,shift=scale(xy(p,eye)),search=scale(time.perf_counter()-start))
    return best

def needs_brake(v,line,s):
    observed=abs(getattr(v,'slope',0.))
    planned=abs(line.at(s+4.)[2]-line.at(s-3.)[2])/7.
    # A previous camera update can still be in the delivery queue while
    # throttle is released. Hold the brake through the stationary recheck.
    if hasattr(getattr(v,'strips',None),'advance')and getattr(v,'fail',0)>=3:return True
    return max(observed,planned)>.052

def relock(page,cam,v,line,s,held,origin,changes,trace,archive):
    tick=time.perf_counter()
    parking=['Space']if needs_brake(v,line,s)or 'Space'in held else []
    buttons(page,parking,held,origin,changes)
    if v.speed>2.3:
        buttons(page,['s',*parking],held,origin,changes)
        page.wait_for_timeout(int(limit(1000.*(v.speed-1.6)/28.,45,185)))
        buttons(page,parking,held,origin,changes)
    page.wait_for_timeout(480)
    # Keep the parking brake held while estimating the pose. Even a visually
    # plausible first frame cannot by itself authorise resumed throttle.
    for attempt in range(4):
        if time.perf_counter()-tick>4.6:break
        t,im=cam.get()
        # Last confirmed frame precedes braking. A turning scooter commonly continues
        # along its final tangent as it coasts. Bias only the seed, never a steering command.
        travel=min(5.,v.delta+min(2.90,v.speed*.78)) if attempt!=1 else v.delta
        bias=limit(v.rot*.28,-.38,.38) if attempt!=1 and abs(v.yaw_step)<.41 else 0.
        hint=angle(v.yaw+limit(v.yaw_step+bias,-1.07,1.07))
        rec=dict(t=scale(t-origin),travel=scale(travel),yaw=scale(hint),state='unmatched',brake=bool(parking))
        trace.append(rec);archive.clear();archive.append(im)
        full=getattr(cam,'observed',None)
        if attempt==2 and full is not None and hasattr(v.strips,'junction'):
            # Attempts zero and two used to retest the same directions on a stopped scooter.
            # Keep all independent scene, new-frame and road checks below.
            from Field.sa_brake_bands import estimate as stationary
            rec['strategy']='braking intervals'
            check=stationary(v.scene,full,v.eye,v.yaw,hint,travel)
        else:
            check=estimate(v.scene,im,v.eye,v.yaw,hint,travel,budget=1.07,line=line,s=s,full=full,rest=attempt!=1)
        if not check:continue
        pos,h,proof=check
        rec.update(state='candidate',eye=pos.tolist(),heading=scale(h),score=proof.copy())
        reproved=False
        if hasattr(getattr(v,'strips',None),'advance')and getattr(cam,'observed',None) is not None:
            from Field.sa_road_shapes import confirm
            approved,audit=confirm(v.scene,cam.observed,pos,h,v.eye,v.yaw)
            rec.update(streetscape=audit)
            if not approved:
                rec['state']='unconfirmed streetscape'
                continue
            pos,h=approved
            reproved=audit['state']=='corrected'
            if audit['state']=='shape':proof['periphery']=True
            proof.update(streetscape=audit['state'],shift=scale(xy(pos,v.eye)))
            rec.update(eye=pos.tolist(),heading=scale(h))
        # The second observation independently verifies direction and rest before a restart.
        page.wait_for_timeout(128)
        u,img=cam.get();archive.append(img)
        full=getattr(cam,'observed',None)
        r=(alignment(v.scene,full[0],pos,h,TILT,448,field=full[1])if proof['periphery']and full is not None
           else alignment(v.scene,img,pos,h,TILT,384))
        rec.update(check=r,interval=scale(u-t))
        if valid(r,True) and .095<np.linalg.norm(r['shift'][:3])<.24 and abs(r['shift'][3])<.014:
            rec['coast']=[]
            for _ in range(3):
                new=pos+np.asarray(r['shift'][:3])
                hnext=angle(h+r['shift'][3])
                if xy(new,v.eye)>5.75 or abs(new[2]-pos[2])>.085:break
                pos,h=new,hnext
                t,im=u,img
                page.wait_for_timeout(175)
                u,img=cam.get();full=getattr(cam,'observed',None)
                archive[:]=[im,img]
                r=(alignment(v.scene,full[0],pos,h,TILT,448,field=full[1])if proof['periphery']and full is not None
                   else alignment(v.scene,img,pos,h,TILT,384))
                rec['coast'].append(dict(t=scale(u-origin),interval=scale(u-t),check=r))
                if not valid(r,True)or abs(r['shift'][3])>.014 or np.linalg.norm(r['shift'][:3])<=.095:break
        if not valid(r,True)or np.linalg.norm(r['shift'][:3])>.095 or abs(r['shift'][3])>.014:continue
        if u-t<.105:continue
        distance,progress,lateral=line.project(pos-.16*bearing(h),near=s,back=2.,ahead=8.5 if reproved else 6.)
        rec.update(state='checked',offset=scale(distance),course=scale(abs(angle(h-line.heading(progress,3.)))))
        if distance>2.15 or abs(angle(h-line.heading(progress,3.)))>1.06:return
        reached=end_stop(line,pos,h,s,progress,u-t,float(np.linalg.norm(r['shift'][:3])))
        rec['runout']=restart(line,pos,h,progress)
        if not reached and not rec['runout']['safe']:
            rec['state']='unsafe restart'
            return
        was_wide=v.prefer_wide
        v.__init__(v.scene,pos,h)
        v.prefer_wide=was_wide or proof['periphery']
        v.prev=sensor_gray(img);v.time=u-origin;v.qtime=u-origin
        proof.update(seconds=scale(time.perf_counter()-tick),check=r['inliers'],along=scale(progress),
                     lateral=scale(lateral),interval=scale(u-t))
        rec.update(state='recovered')
        proof['parking']=bool(parking)
        proof['terminal']=reached
        buttons(page,[],held,origin,changes)
        archive.clear();return proof
