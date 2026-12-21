"""Confirm a fresh seated camera pose after coasting to a stop. Never advance on odometry alone."""
from Field.sa_bike import Rider,TILT
from Field.sa_vision import *
from Field.sa_trial import buttons

def estimate(scene,frame,eye,last_yaw,hint,travel,*,budget=.92,line=None,s=0.,full=None):
    start=time.perf_counter();tests=0;best=None
    midpoint=last_yaw+.5*angle(hint-last_yaw)
    # An unconfirmed motion prior only seeds the solve. Include a stationary and a coast hypothesis.
    step=limit(travel,0.,4.)
    distance=[]
    for d in (step,step+.72,.45*step,0.,step+1.55,4.2,2.1,3.35,5.):
        if all(abs(d-q)>.32 for q in distance):distance.append(d)
    alternatives=[]
    for d in distance:
        first=eye+d*bearing(midpoint)
        if line is not None:first[2]=line.at(s+d)[2]+1.55
        headings=cylinder(scene,frame,first,hint,TILT,span=115)
        for h,c in headings[:2]+[(hint,.10),(midpoint,.071),(last_yaw,.06)]:
            if abs(angle(h-last_yaw))>1.47 or c<.045:continue
            point=eye+d*bearing(last_yaw+.5*angle(h-last_yaw))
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

def relock(page,cam,v,line,s,held,origin,changes):
    tick=time.perf_counter()
    buttons(page,[],held,origin,changes)
    if v.speed>2.3:
        buttons(page,['s'],held,origin,changes)
        page.wait_for_timeout(int(limit(1000.*(v.speed-1.6)/28.,45,185)))
        buttons(page,[],held,origin,changes)
    page.wait_for_timeout(480)
    for _ in range(3):
        t,im=cam.get()
        hint=angle(v.yaw+limit(v.yaw_step,-1.07,1.07))
        check=estimate(v.scene,im,v.eye,v.yaw,hint,v.delta,budget=.86,line=line,s=s,full=getattr(cam,'observed',None))
        if not check:continue
        pos,h,proof=check
        # The second observation independently verifies direction and rest before a restart.
        page.wait_for_timeout(128)
        u,img=cam.get()
        full=getattr(cam,'observed',None)
        r=(alignment(v.scene,full[0],pos,h,TILT,448,field=full[1])if proof['periphery']and full is not None
           else alignment(v.scene,img,pos,h,TILT,384))
        if not valid(r,True)or np.linalg.norm(r['shift'][:3])>.095 or abs(r['shift'][3])>.014:continue
        distance,progress,lateral=line.project(pos-.16*bearing(h),near=s,back=2.,ahead=6.)
        if distance>2.15 or abs(angle(h-line.heading(progress,3.)))>1.06:return
        v.__init__(v.scene,pos,h)
        v.prev=sensor_gray(img);v.time=u-origin;v.qtime=u-origin
        proof.update(seconds=scale(time.perf_counter()-tick),check=r['inliers'],along=scale(progress),
                     lateral=scale(lateral),interval=scale(u-t))
        return proof
