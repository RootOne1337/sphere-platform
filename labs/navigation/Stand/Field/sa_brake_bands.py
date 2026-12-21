"""Search overlapping ranges of braking travel, preserving full-view proof requirements."""
import time
from Field.sa_road_witness import road_height,alignment,angle,valid,TILT,bearing,math,np,score
from Field.sa_strip_ncc import part
from Field import xy,scale


def seeds(scene,prior,old,hint,travel,im,field):
    # Approximate constant curvature with an extra lateral allowance.
    x=angle(hint-old)
    base=prior+travel*bearing(old+x*.5)
    z=road_height(scene,[prior,base],old)
    if not np.isfinite(z).all() or abs(z[0]-prior[2])>.25:return []
    base[2]+=z[1]-z[0]
    b,samples,f=part(scene,im,base,hint,w=352,field=field)
    if len(samples)<2400:return []
    dx,dist,turn=np.meshgrid(np.array([-.15,0.,.15]),np.arange(max(-.16,travel-1.15),min(5.85,travel+1.15),.087),np.arange(-.426,.431,.014))
    t=turn.ravel()
    ds=dist.ravel()
    cand=old+x*.5+t*.5
    h=hint+t
    point=prior+np.column_stack((ds*np.cos(cand)+dx.ravel()*np.sin(h),ds*np.sin(cand)-dx.ravel()*np.cos(h),np.zeros_like(ds)))
    point[:,2]=base[2]+(ds-travel)*(z[1]-z[0])/max(.5,travel)
    def togrid(p,h):
        diff=p-base
        return np.ascontiguousarray(np.column_stack((diff@bearing(hint-math.pi*.5),diff@bearing(hint),diff[:,2],h-hint)),'f')
    a=score(b,samples[::max(1,len(samples)//214)].copy(),f,togrid(point,h))
    top=np.argpartition(a,-60)[-60:]
    g,h2=point[top],h[top]
    dx,dy,dh,dz=np.meshgrid([-.053,0.,.053],[-.046,0.,.046],[-.009,0.,.009],[-.047,0.,.047])
    nr=len(dx.ravel())
    d=np.tile(dx.ravel(),len(g));u=np.tile(dy.ravel(),len(g))
    height=np.tile(dz.ravel(),len(g))
    hv=np.repeat(h2,nr)+np.tile(dh.ravel(),len(g))
    full=np.repeat(g,nr,axis=0)+np.stack([np.sin(hv)*d+np.cos(hv)*u,-np.cos(hv)*d+np.sin(hv)*u,height],1)
    fine=score(b,samples[::max(1,len(samples)//540)].copy(),f,togrid(full,hv))
    rank=np.argpartition(fine,-52)[-52:]
    m=score(b,samples,f,togrid(full[rank],hv[rank]))
    keep=[]
    for j in np.argsort(-m):
        k=rank[j];p=full[k];az=hv[k]
        if any(xy(e,p)<.21 and abs(angle(az-h))<.035 for e,h,c in keep):continue
        keep.append((p,float(az),float(m[j])))
        if len(keep)>=4:break

    return keep

def fit_pose(scene,im,field,seed,yaw):
    p=seed.copy()
    az=yaw
    pitch=TILT
    for width in (304,368,448):
        r=alignment(scene,im,p,az,pitch,width,field=field)
        if not valid(r,width==448):return
        step=np.asarray(r['shift'])
        if np.linalg.norm(step[:3])>.45 or abs(step[3])>.086 or abs(step[4])>.023:return
        p+=step[:3]
        az=angle(az+step[3])
        pitch+=step[4]
    if (r['sectors']<3 or r['spread']<.06 or np.linalg.norm(step[:3])>.068
        or abs(step[3])>.012 or abs(pitch-TILT)>.012 or xy(p,seed)>.50 or abs(p[2]-seed[2])>.14):return
    return p,az,r


def estimate(scene,full,eye,last_yaw,hint,travel,*,budget=.94):
    if full is None or not np.isfinite([*eye,last_yaw,hint,travel]).all():return
    t=time.perf_counter()
    frame,field=full
    if abs(field-114.61)>.01 or abs(angle(hint-last_yaw))>1.08:return
    plan=[]
    for mid in (round(min(4.65,max(.80,travel)),2),.96,2.52,4.14,4.93):
        if not any(abs(mid-x)<.42 for x in plan):plan.append(mid)
    count=0
    for mid in plan:
        if time.perf_counter()-t>budget:return
        for p,h,c in seeds(scene,eye,last_yaw,hint,mid,frame,field):
            if time.perf_counter()-t>budget:return
            if c<.16:continue
            count+=1
            q=fit_pose(scene,frame,field,p,h)
            if not q:continue
            pos,az,r=q
            if (xy(pos,eye)>5.75 or (pos-eye)@bearing(last_yaw)<-.45
                or abs(angle(az-last_yaw))>.82):continue
            # This is a candidate only. The caller must independently verify a new
            # full view, competing positions, the standstill and lane clearance.
            return pos,az,dict(inliers=r['inliers'],ratio=r['ratio'],residual=r['residual'],tried=count,
                   periphery=True,shift=scale(xy(pos,eye)),search=scale(time.perf_counter()-t),band=mid,corr=scale(c))
