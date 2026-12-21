"""Input-only pedestrian, parking, scooter and pedestrian transfers on the existing closed course.
The stand supplies an ordered list of destinations. Simulation state is kept out of control.
"""
from Field.sa_ride import (course,command,grade,Rider,buttons,record,alignment,cylinder,valid,
                           film,Places,fixtures,TILT)
from Field.sa_long import *
from Field.sa_pavement import check as floor_check

class FootLink:
    """Stationary multi-view recovery for a short approach without a camera bank."""
    look=Trip.look
    def __init__(self):
        from types import SimpleNamespace
        self.map=SimpleNamespace(metres=0.)
        self.rolls=[]
    def update(self,vision,s,xte,im):
        self.map.metres=s


def right(h):
    return bearing(h-math.pi*.5)

def surface_height(nav,point):
    x,y,z=point
    height=min(nav.levels(x,y),key=lambda q:abs(q-z),default=None)
    if height is None or abs(height-z)>.37:raise ValueError('No pavement at transfer')
    return [float(x),float(y),float(height)]

def route_with_parking(label,start,length_m,walk=12.,tail=12.,curb=1.28):
    if label=='original':raise ValueError('Missing lane survey')
    route,centre=course(label,start,length_m)
    def ease(m):
        u=limit((m-1.)/15.,0.,1.)
        return u*u*(3.-2.*u)
    points=[]
    for p,s in zip(centre.p,centre.s):
        # Pull out and pull in near the kerb, follow the outer lane between parking areas.
        weight=1.-ease(min(s,centre.total-s))
        points.append((np.asarray(p)+weight*curb*right(centre.heading(s,4.))).tolist())
    ride=Arc(points)
    begin=np.array(centre.p[0]);end=np.array(centre.p[-1])
    h=centre.heading(0.,2.);q=centre.heading(centre.total,2.)
    with walking_mesh()as nav,pavement(nav)as surface:
        from Field.sa_pavement import type_at
        def corridor(anchor,yaw,distance,depth):
            along=bearing(yaw);side=right(yaw)
            u=np.linspace(depth,distance,max(2,math.ceil(abs(depth-distance)/.4)))
            for width in [3.47,3.27,3.70,3.06,3.91,4.1]:
                path=[]
                for step in u:
                    a=anchor+step*along+side*width
                    try:p=surface_height(nav,a)
                    except ValueError:break
                    path.append(p)
                if len(path)!=len(u):continue
                for a,b in zip(path,path[1:]):
                    r=surface._measure(a,b,samples=6)
                    if r['bodyIntersections']or not all(type_at(k)in ('footpath','paving')for k in r['profile']):break
                else:return path,width
            raise ValueError('No verified footpath for transfer')
        pre,d1=corridor(begin,h,-2.3,-walk)
        post,d2=corridor(end,q,tail,3.25)
    first=[pre[0],pre[-1],ride.p[0]]
    final=[ride.p[-1],post[0],post[-1]]
    route.update(start=first[0],vehicle=first[-1],end=final[-1])
    for leg,path in zip(route['legs'],(first,ride.p,final)):
        leg.update(path=path,length=length(path))
    meta=dict(standOff=curb,firstSidewalk=d1,lastSidewalk=d2,bikeDirection=h,finalDirection=q,
              plannedApproach=scale(length(first)),plannedDeparture=scale(length(final)))
    return route,ride,meta

def relock_on_foot(scene,image,bike_eye,bike_yaw,*,midpoints=False):
    # The dismount side, orientation and exact foot position are unknown.
    # Propose both sides of the visually located bike. Require independent first-person fits.
    start=time.perf_counter();q=PITCH
    ref=bike_eye.copy()-.16*bearing(bike_yaw)
    ref[2]+=.07
    candidates=[]
    for d in (-.94,.94,0.):
        p=ref+d*right(bike_yaw)
        for h,score in cylinder(scene,image,p,bike_yaw,q,span=305):
            candidates.append((score,d,h))
    attempts=[]
    ordered=sorted((x for x in candidates if x[0]>=.045),reverse=True)
    if midpoints:
        # Keep the original matches first. A dismount may finish halfway
        # between a wheel track and the outer side step. Try the parked
        # bearing before fitting the nearest observed yaw peaks.
        for side in (-.47,.47):
            ordered.append((None,side,bike_yaw))
            origin=ref+side*right(bike_yaw)+.21*bearing(bike_yaw)
            for az,gap in cylinder(scene,image,origin,bike_yaw,q,span=305)[:3]:
                if gap>=.045:ordered.append((gap,side,az))
    for score,d,h in ordered:
        q=PITCH;eye=ref+d*right(bike_yaw)+.21*bearing(h)
        row=dict(score=scale(score)if score is not None else None,side=d,heading=scale(h));attempts.append(row)
        for w in (224,256,320,384):
            result=alignment(scene,image,eye,h,q,w)
            if not result or result['inliers']<30 or result['ratio']<.40:break
            dx=np.array(result['shift'])
            if np.linalg.norm(dx[:3])>.82 or abs(dx[2])>.34 or abs(dx[3])>.117 or abs(dx[4])>.060:break
            eye+=dx[:3];h=angle(h+dx[3]);q+=dx[4]
            row.update(steps=w,points=result['inliers'],ratio=result['ratio'],residual=result['residual'])
            if xy(eye,ref)>2.35 or abs(q-PITCH)>.032:break
            if w<320:continue
            if not valid(result,True)or np.linalg.norm(dx[:3])>.085 or abs(dx[3])>.012:break
            if w==384 and result['sectors']>=3 and result['ratio']>=.78 and abs(q-PITCH)<.015:
                if midpoints:
                    from Field.sa_foot_witness import corroborate
                    row['context']=corroborate(scene,image,eye,h,q)
                    if not row['context']['confirmed']:break
                v=Vision(scene,eye,h,q);v.prev=sensor_gray(image)
                return v,dict(elapsed=scale(time.perf_counter()-start),attempts=attempts,pose=[*v.pos,h,q],midpoint=abs(d)==.47)
    return None,dict(elapsed=scale(time.perf_counter()-start),attempts=attempts)

def final_approach(v,bike,route):
    # Get clear of the parked scooter on the side where the player stepped down.
    pt=v.pos.copy();pt[2]-=1.56
    line=route['legs'][2]['path']
    h=longitude(line[1],line[-1])
    position=bike.eye-.16*bearing(bike.yaw)
    side=right(h)
    forward=bearing(h)
    clearance=(pt-position)@side
    ahead=(pt-position)@forward
    path=[pt.tolist()]
    if clearance<.6 and ahead<1.6:
        path.append((pt+forward*(1.85-ahead)).tolist())
    path.extend(line[1:])
    if length(path)>28.:raise ValueError('Unexpected parking offset')
    return path

def traverse(page,cam,v,line,route,name,video):
    changes=[];walk=[];rows=[];last=[]
    origin=time.perf_counter()
    data=dict(foot=walk,rows=rows,keys=changes,tail=last)
    def done(reason):
        data.update(reason=reason,duration=scale(time.perf_counter()-origin))
        return data,origin
    def press():
        held=set()
        buttons(page,['f'],held,origin,changes)
        page.wait_for_timeout(120)
        buttons(page,[],held,origin,changes)
    with record(page,name if video else None):
        start=v.pos.copy();start[2]-=1.56
        path=[start.tolist(),*route['legs'][0]['path'][1:]]
        if xy(start,route['start'])>1.3:return done('unexpected measured origin')
        data['approach']=path
        approach=FootLink()
        data['approachSweeps']=approach.rolls
        rs=control(page,cam,v,path,23,origin,changes,walk,None,approach)
        if rs!='arrived':return done('approach '+rs)
        page.wait_for_timeout(540)
        data['mount']=scale(time.perf_counter()-origin)
        print('at bike',v.pos,scale(xy(v.pos,line.p[0])),flush=True)
        press();page.wait_for_timeout(3370)
        data['transition']=scale(time.perf_counter()-origin)
        if hasattr(cam,'riding'):cam.riding=True
        expected=np.array(line.p[0])+[0.,0.,1.5]
        for _ in range(3):
            t,im=cam.get()
            facing=line.heading(0.,2.)
            headings=cylinder(v.scene,im,expected,facing,TILT,span=128)
            # A single pole near a retaining wall can cause a stronger but incorrect yaw peak.
            # The parked bearing is only a proposal. Always require a pair of geometric checks.
            choices=[facing]+[x for x,c in headings if c>.085]+[facing-.17,facing+.17]
            for az in choices:
                bike=Rider(v.scene,expected,az)
                if not bike.update(im,t-origin,set())or bike.last['inliers']<55 or bike.last['ratio']<=.68:continue
                match=alignment(v.scene,im,bike.eye,bike.yaw,TILT,384)
                if valid(match,True)and np.linalg.norm(match['shift'][:3])<.09:break
            else:
                if getattr(cam,'observed',None) is None:continue
                from Field.sa_parking import stopped,ground_seat
                bike=None
                if hasattr(getattr(cam,'strips',None),'advance'):
                    bike=ground_seat(page,cam,v.scene,im,line.p[0],facing,t,origin)
                if bike is None:bike=stopped(cam,v.scene,origin,line.p[0],facing)
                if bike is None:continue
            break
        else:
            cv2.imwrite(str(NATIVE/f'{name}-seat.jpg'),im)
            return done('seat unconfirmed')
        data['firstSeat']=bike.last
        bike.strips=getattr(cam,'strips',None)
        result=command(page,cam,bike,line,name,rows,origin,changes,line.total/3.5+22.)
        page.wait_for_timeout(610)
        data['rideStatus']=result
        if result!='arrived':return done(result)
        # Recheck standstill from pixels before allowing F.
        t,im=cam.get()
        if not bike.update(im,t-origin,set(),getattr(cam,'observed',None)) or abs(bike.speed)>.52:return done('stop unconfirmed')
        data['stopped']=bike.last
        data['dismount']=scale(time.perf_counter()-origin)
        print('stop',bike.eye,bike.speed,flush=True)
        press();page.wait_for_timeout(3050)
        if hasattr(cam,'riding'):cam.riding=False
        t,im=cam.get()
        cv2.imwrite(str(NATIVE/f'{name}-exit.jpg'),im,[cv2.IMWRITE_JPEG_QUALITY,94])
        foot,info=relock_on_foot(bike.scene,im,bike.eye,bike.yaw,midpoints=hasattr(getattr(cam,'strips',None),'advance'))
        data['exitCheck']=info
        if foot is None:return done('exit unconfirmed')
        if info.get('midpoint'):
            page.wait_for_timeout(114)
            t2,again=cam.get()
            fresh=alignment(bike.scene,again,foot.eye,foot.yaw,foot.pitch,448)
            info.update(followup=fresh,interval=scale(t2-t))
            if t2-t<.105 or not valid(fresh,True)or fresh['sectors']<3:return done('exit unconfirmed')
            change=np.asarray(fresh['shift'])
            if np.linalg.norm(change[:3])>.075 or abs(change[3])>.014:return done('exit unconfirmed')
            foot.prev=sensor_gray(again)
        path=final_approach(foot,bike,route)
        data.update(depart=scale(time.perf_counter()-origin),departure=path)
        print('on foot',info['elapsed'],info['pose'],flush=True)
        departure=FootLink()
        data['departureSweeps']=departure.rolls
        result=control(page,cam,foot,path,30,origin,changes,last,None,departure)
        page.wait_for_timeout(580)
        return done('arrived'if result=='arrived'else'departure '+result)

def grade_transfer(data):
    s=np.asarray([u for u in data['skeleton']if u[0]>=0])
    stop=data.get('dismount',data['duration'])
    # No dismount or final walking samples may contribute to steering, braking or speed.
    subset={**data,'reason':data.get('rideStatus',data['reason']),'duration':stop}
    for key in ('body','skeleton','keys'):subset[key]=[u for u in data[key]if u[0]<stop]
    bike=grade(subset)
    start=s[s[:,0]<data.get('mount',data['duration'])]
    end=s[s[:,0]>=data.get('depart',1.e9)]
    report=dict(name=data['name'],reason=data['reason'],arrived=False,duration=data['duration'],
                bike=bike,initialError=scale(xy(start[0,2:4],data['approach'][0]))if 'approach'in data else None,
                timeToFix=data['seed']['fromFirstFrame'],mode=data['seed']['mode'],health=scale(min(a[6]for a in data['body']if a[0]>=0)),
                setup=data['meta'],conditions=data['conditions'][0:1]+data['conditions'][-1:])
    report['entryPressed']=sum(key=='f' and active for _,key,active in data['keys'])
    report['actions']=len(data['keys'])
    def pedestrian(samples,rows,point,surface):
        audit=floor_check(surface,samples)if len(samples)>10 and xy(samples[0,2:4],samples[-1,2:4])>.5 else None
        good=[a for a in rows if a['accepted']]
        delta=[]
        if good:
            t=np.array([q['t']for q in good])
            actual=np.stack([np.interp(t,samples[:,0],p)for p in samples[:,2:4].T],axis=1)
            delta=np.linalg.norm(actual-np.array([q['pose'][:2]for q in good]),axis=1)
        return dict(samples=len(samples),images=len(rows),located=len(good),error=stats(delta)if len(delta)else None,
                finish=scale(xy(samples[-1,2:4],point)),onFoot=bool(samples[:,12].all()and not samples[:,11].any()),
                ground=audit)
    with walking_mesh()as nav,pavement(nav)as surface:
        if len(start)>1:report['approach']=pedestrian(start,data['foot'],data['path'][0],surface)
        if len(end)>1:report['departure']=pedestrian(end,data['tail'],data['goal'],surface)
    seated=s[s[:,11]>0];target=Arc(data['path'])
    # Score the actual trajectory against independently directed check points, in time order.
    checks=[];cursor=0
    for d in np.linspace(0,target.total,6)[1:]:
        goal=target.at(d)
        dist=np.linalg.norm(seated[cursor:,2:4]-goal[:2],axis=1)
        if not len(dist)or dist.min()>2.1:break
        j=int(np.argmin(dist))
        checks.append(dict(at=scale(d),seconds=scale(seated[cursor+j,0]),error=scale(dist[j])))
        cursor+=j+1
    report.update(checkpoints=checks,rideMetres=scale(target.total))
    if 'exitCheck'in data:report.update(exitSeconds=data['exitCheck']['elapsed'])
    if 'depart'in data and 'departure'in report:
        report['departure'].update(start=data['depart'])
    if 'approach'in report and 'departure'in report:
        a=report['approach'];b=report['departure']
        valid=bool(data['status'][0]==9 and not data['status'][4] and report['health']>0)
        report.update(arrived=bool(data['reason']=='arrived'and valid and a['onFoot']and a['finish']<1.6
             and b['onFoot']and b['finish']<1.6 and len(checks)==5 and bike['arrived']and report['entryPressed']==2
             and not bike['paint']['crossed'] and not bike['paint']['uncoveredCruise']))
    return report

def rescore(name):
    if not re.fullmatch('[a-z0-9-]+',name):raise ValueError(name)
    trace=NATIVE/(name+'.json');data=read(trace)
    report=grade_transfer(data)
    report.update(trace=digest(trace))
    if data['video']:report.update(video=film(NATIVE/(name+'.webm')))
    save('sa-'+name,report)
    bike=report['bike']
    print(name,report['reason'],report['arrived'],report.get('approach',{}).get('finish'),bike.get('travel'),bike.get('endpoint'),
           bike.get('paint',{}).get('outside'),report.get('departure',{}).get('finish'),flush=True)
    return report

def mixed(name,label,start,metres,video=False,world=False,hour=12,weather=1,optics=0):
    if not re.fullmatch('[a-z0-9-]+',name)or any((NATIVE/f'{name}{z}').exists()for z in ('.json','.webm','-reject.json')):raise ValueError(name)
    route,line,meta=route_with_parking(label,start,metres)
    setup=preset()[0]
    setup.update(scenario('transfers',route,hour,weather,traffic_test=True)[0])
    bank=visual_bank(not world,optics,np.vstack([fixtures(),route['start']]))
    obs=Observer()
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground())as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(720)
        if optics:
            from Field.sa_wide import WideCamera,select_lens
            select_lens(page,optics)
            cam=WideCamera(page,optics)
        else:cam=Camera(page)
        meta.update(optics=optics)
        cam.get();tic=time.perf_counter()
        measured=locate(bank,page,cam,name)
        if not measured:raise ValueError('Cannot locate starting point')
        foot,_,seed=measured
        if line.total<=320:
            from Field.ray_bank import sc
            a=np.asarray([route['start'],*line.p,route['end']]);lo=a.min(0);hi=a.max(0)
            foot.scene=sc.Scene((lo[0]-19.,hi[0]+19.,lo[1]-19.,hi[1]+19.),REV,texture_limit=256)
        seed['prepared']=scale(time.perf_counter()-tic)
        data,origin=traverse(page,cam,foot,line,route,name,video)
        data.update(name=name,label=label,start=start,path=line.p,seed=seed,goal=route['end'],status=status(page),
                  video=video,meta=meta,**obs.export(origin))
        # A map sample may be a numpy scalar. Keep I/O failures separate from motion results.
        for sequence in (data['rows'],data['foot'],data['tail']):
            for item in sequence:
                for k,v in item.items():
                    if isinstance(v,np.generic):item[k]=v.item()
        write(NATIVE/(name+'.json'),data)
    return rescore(name)

if __name__=='__main__':
    if len(sys.argv)==2:rescore(sys.argv[1])
    else:mixed(sys.argv[1],sys.argv[2],float(sys.argv[3]),float(sys.argv[4]),'--video'in sys.argv,'--world'in sys.argv,optics=1 if '--wide'in sys.argv else 0)
