"""Only compare complete poses. A far skyline fit cannot outrank missing near geometry."""
import time
from Field.sa_road_witness import scene_parts,road_height,alignment,angle,valid,TILT,bearing,math,np,score
from Field.sa_wide import forward,OPTICS
from Field import scale,xy


def candidate(scene,middle,frame,field,point,heading):
    p=point.copy()
    h=float(heading)
    for w in (256,304,352,480):
        if w<480:r=alignment(scene,middle,p,h,TILT,w)
        else:r=alignment(scene,frame,p,h,TILT,w,field=field)
        if not valid(r,False):return
        shift=np.asarray(r['shift'])
        if abs(shift[4])>.022 or np.linalg.norm(shift[:3])>.82:return
        p+=shift[:3]
        h=angle(h+shift[3])
    if not valid(r,True)or np.linalg.norm(shift[:3])>.095 or r['sectors']<3:return
    if xy(p,point)>1. or abs(p[2]-point[2])>.25 or abs(angle(h-heading))>.158:return
    return p,h,r


def support(scene,frame,field,pose):
    p,h,r=pose
    static=np.zeros((1,4),'f')
    obs,f,upper,lower=scene_parts(scene,frame,p,h,field,w=512)
    if len(upper)<585 or len(lower)<1300:return
    # After the joint pose fit the camera is fixed. Neither region can pick
    # a different yaw or shift to improve its own correlation.
    high=float(score(obs,upper,f,static)[0])
    low=float(score(obs,lower,f,static)[0])
    if not (math.isfinite(high)and math.isfinite(low)):return
    return dict(high=scale(high),low=scale(low),support=[len(upper),len(lower)],inliers=r['inliers'],
                ratio=r['ratio'],residual=r['residual'],total=scale(high+low))


def choose(rows):
    if not rows:return None,'insufficient'
    i=max(range(len(rows)),key=lambda i:rows[i]['total'])
    best=rows[i]
    if best['high']<.305 or best['low']<.32:return None,'weak'
    for k,row in enumerate(rows):
        if i==k:continue
        if best['total']-row['total']<.09:return None,'ambiguous'
        if best['high']+.015<row['high']or best['low']+.015<row['low']:return None,'conflict'
    if best['coast']>8. or best['forward']<-.45 or best['angle']>.38:return None,'outside'
    return i,'corrected'if abs(best['shift'])>.5 else 'anchored'


def confirm(scene,full,eye,h,prior,old_h):
    start=time.perf_counter()
    frame,field=full
    rows=[]
    def finish(state,value=None):
        return value,dict(state=state,tests=len(offsets),alternatives=rows,seconds=scale(time.perf_counter()-start))
    # Search back to just behind the last pose, also beyond the allowed
    # acceleration envelope. The extra hypotheses can veto, never release.
    travel=float((eye-prior)@bearing(h))
    offsets=.4*np.arange(-math.ceil((max(0.,travel)+1.2)/.4),1+math.ceil((10.4-min(0.,travel))/.4))
    if abs(field-OPTICS[1][0])>.01 or abs(travel)>8.:return finish('calibration')
    points=eye+offsets[:,None]*bearing(h)
    z=road_height(scene,points,h)
    ref=z[offsets==0.][0]
    if not np.isfinite(ref)or abs(ref-eye[2])>.25:return finish('surface')
    points[:,2]+=z-ref
    middle=forward(frame,1,True)
    options=[]
    for d,point in zip(offsets,points,strict=True):
        if not np.isfinite(point).all()or abs(point[2]-eye[2])>.28*abs(d)+.095:continue
        if any(xy(pos,point)<.60 for pos,_ in options):continue
        pose=candidate(scene,middle,frame,field,point,h)
        if pose is None:continue
        p,az,r=pose
        if any(xy(pos,p)<.48 for pos,_ in options):continue
        info=support(scene,frame,field,pose)
        if info is None:continue
        info.update(shift=scale((p-eye)@bearing(h)),coast=scale(xy(prior,p)),
                    forward=scale((p-prior)@bearing(old_h)),angle=scale(abs(angle(az-old_h))))
        rows.append(info)
        options.append((p,az))
    i,state=choose(rows)
    return finish(state,None if i is None else options[i])
