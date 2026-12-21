"""Use the full field of view to verify short turns under dim light."""
from Field.sa_road_flow import advance,estimate,coast,grade_seed,dark,preload,TILT,np
from Field.sa_vision import alignment,valid,angle
from Field.sa_lights import lights


def detail(scene,frame,p,h,field):
    # Keep the physical head pitch fixed as an invariant across candidate seeds.
    a=alignment(scene,frame,p,h,TILT,416,field=field)
    if not valid(a,False):return
    v=np.asarray(a['shift'])
    if np.linalg.norm(v[:3])>.58 or abs(v[2])>.224 or abs(v[3])>.094 or abs(v[4])>.024:return
    q=angle(h+v[3])
    b=alignment(scene,frame,p+v[:3],q,TILT+v[4],480,field=field)
    if not valid(b,True)or b['sectors']<3:return
    u=np.asarray(b['shift'])
    if np.linalg.norm(u[:3])>.105 or abs(u[3])>.014 or abs(u[4]+v[4])>.018:return
    if np.linalg.norm(u[:3]+v[:3])>.62 or abs(u[2]+v[2])>.216:return
    b['bend']=[a['inliers'],a['ratio'],b['inliers'],b['ratio']]
    return p+v[:3]+u[:3],angle(q+u[3]),TILT+v[4]+u[4],b
from Field.sa_strip_ncc import grid,score,part,bearing

def propose(b,pts,f):
    """Road patches supply a prior only. No unverified maximum can be returned as a fix."""
    if len(pts)<2700:return
    sel=pts[::max(1,len(pts)//230)].copy()
    offsets=grid((5,7,2,4),(.076,.097,.046,.017))
    coarse=score(b,sel,f,offsets)
    indices=np.argpartition(coarse,-12)[-12:]
    if coarse[indices].max()<.265:return
    seeds=(offsets[indices,None,:]+grid((1,1,1,1),(.029,.049,.022,.008))).reshape(-1,4)
    t=pts[::max(1,len(pts)//680)].copy()
    rank=score(b,t,f,seeds)
    best=seeds[rank.argmax()]
    for m in (1.,.52,.25):
        fine=best+grid((1,1,1,1),(.018,.031,.012,.005))*m
        r=score(b,t,f,fine)
        best=fine[r.argmax()]
    total=float(score(b,pts,f,best[None,:])[0])
    if not np.isfinite(total) or total<.233:return
    return best,total


def bend(scene,frame,p,h,field):
    result=propose(*part(scene,frame,p,h,field=field))
    if result is None:return detail(scene,frame,p,h,field)
    v,corr=result
    seed=p+bearing(h)*v[1]+bearing(h-np.pi*.5)*v[0]+[0.,0.,v[2]]
    q=angle(h+v[3])
    # Measure feature motion on a new full frame including the opposite kerb and skyline.
    a=alignment(scene,frame,seed,q,TILT,336,field=field)
    if not valid(a,True)or a['sectors']<3 or a['spread']<.16:return
    u=np.asarray(a['shift'])
    fix=seed+u[:3]
    yaw=angle(q+u[3])
    if (np.linalg.norm(fix-p)>.77 or abs(fix[2]-p[2])>.158 or abs(angle(yaw-h))>.094
        or abs(u[4])>.016 or np.linalg.norm(u[:3])>.16 or abs(u[3])>.032):return
    if a['ratio']<.815 or a['inliers']<102 or a['residual']>.44 or corr<.29 or np.linalg.norm(fix-p)>.46:
        second=alignment(scene,frame,fix,yaw,TILT+u[4],416,field=field)
        if not valid(second,True)or second['sectors']<3 or second['spread']<.2:return
        z=np.asarray(second['shift'])
        if np.linalg.norm(z[:3])>.069 or abs(z[3])>.011 or abs(u[4]+z[4])>.016:return
        a=second
        fix=fix+z[:3]
        yaw=angle(yaw+z[3])
        u+=z
    a['bend']=[round(corr,4),*[round(float(x),4)for x in v]]
    return fix,yaw,TILT+u[4],a
