"""One reference for the lane tests, then a fresh view to check the full intersection."""
from Field.sa_turn_flow import advance,estimate,coast,grade_seed,dark,preload,TILT,np,lights
from Field.sa_turn_flow import propose,alignment,valid,bearing,angle
from Field.sa_strip_ncc import part,peak,confirm,constrained
import time


def verify(scene,frame,p,h,field,seed,q,kind,corr):
    a=alignment(scene,frame,seed,q,TILT,304,field=field)
    if not valid(a) or a['sectors']<3 or a['spread']<.06:return
    u=np.array(a['shift'])
    fix=seed+u[:3]
    yaw=angle(q+u[3])
    pitch=TILT+u[4]
    if abs(u[4])>.024 or np.linalg.norm(u[:3])>.35 or abs(u[3])>.071:return
    if (not valid(a,True) or a['ratio']<.82 or a['inliers']<116 or a['residual']>.44
            or np.linalg.norm(u[:3])>.11 or abs(u[3])>.031 or np.linalg.norm(fix-p)>.48):
        second=alignment(scene,frame,fix,yaw,pitch,384,field=field)
        if not valid(second,True)or second['sectors']<3 or second['spread']<.12:return
        z=np.asarray(second['shift'])
        if np.linalg.norm(z[:3])>.070 or abs(z[3])>.010:return
        a=second
        fix=fix+z[:3]
        yaw=angle(yaw+z[3])
        pitch+=z[4]
    if (np.linalg.norm(fix-p)>.77 or abs(fix[2]-p[2])>.158 or abs(angle(yaw-h))>.102
            or abs(pitch-TILT)>.016):return
    a['bend']=[kind,round(corr,4),round(float((fix-p)@bearing(h)),4)]
    return fix,yaw,pitch,a


def consistent(step,tick,speed,braking,advance):
    if braking or speed<2.8 or tick<=.018 or step<.095:return True
    # A speed of 6 m/s followed by zero (or negative) progress over 34 ms
    # on the flat is not evidence to accept from repeating paint alone.
    threshold=max(.132,.34*step+.048)
    return advance>.15*step and abs(advance-step)<=threshold


def junction(scene,frame,p,h,field,grade,allow,start,*,motion=None):
    b,pts,f=part(scene,frame,p,h,field=field)
    if len(pts)<3400:return
    test=np.arange(len(pts))%3==0
    answer=peak(b,pts[~test],f)
    if not answer:return
    if allow:
        v,corr,coarse=answer
        def coherent(delta):
            if motion is None:return True
            return consistent(*motion,motion[0]+float(delta[1]))
        if corr<.487 or not coherent(v):
            local,quality=constrained(b,pts[~test],f,grade)
            if coherent(local) and quality>corr+.008:
                answer=local,quality,coarse
        accepted=confirm(b,pts,f,p,h,answer,test,grade)
        if accepted and coherent(accepted[-1]['strip']['shift']):return accepted
    # Unlike a standalone strip, a poor correlation may still supply a search
    # origin, never a measurement. Reproject features across three or more sectors.
    v,corr,_=answer
    def candidate(v,c,k):
        seed=p+bearing(h)*v[1]+bearing(h-np.pi*.5)*v[0]+[0.,0.,v[2]]
        return verify(scene,frame,p,h,field,seed,angle(h+v[3]),k,c)
    if corr>=.18:
        hit=candidate(v,corr,'near')
        if hit:return hit
    if time.perf_counter()-start>.068:return
    result=propose(b,pts,f)
    if result is not None:
        shift,q=result
        if corr<.18 or np.linalg.norm(shift[:3]-v[:3])>.075 or abs(shift[3]-v[3])>.018:
            return candidate(shift,q,'wide')
    if time.perf_counter()-start<.067:
        return verify(scene,frame,p,h,field,p,h,'centre',0.)
