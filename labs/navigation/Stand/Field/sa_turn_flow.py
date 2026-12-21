"""Use the full field of view to verify short turns under dim light."""
from Field.sa_road_flow import advance,estimate,coast,grade_seed,dark,preload,TILT,np
from Field.sa_vision import alignment,valid,angle


def bend(scene,frame,p,h,field):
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
