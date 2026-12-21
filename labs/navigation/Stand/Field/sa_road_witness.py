"""Check longitudinal ambiguity from the streetscape outside the drivable ground."""
from Field.sa_strip_ncc import score,stretch,TILT,cv2,np,math,gray,bearing

def scene_parts(scene,image,eye,h,field,w=512):
    height=w*9//16
    f=w*.5/math.tan(math.radians(field*.5))
    rgb,dep,rays=scene.view(eye,h,TILT,w=w,h=height,focal=f)
    u=gray(cv2.resize(image,(w,height),interpolation=cv2.INTER_AREA))
    a=stretch(cv2.GaussianBlur(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),(3,3),.65))
    b=stretch(u)
    y,x=np.ogrid[:height,:w]
    xx=abs((x+.5)/w-.5)
    yy=(y+.5)/height
    rel=rays[:,:,2]*dep
    fieldview=(xx<.47)&(yy>.048)&(yy<.66)&((xx>.28)|(yy<.34))
    good=fieldview&(dep>3.5)&(dep<138.)&(abs(a)>.28)
    high=(rel>-.93)&(yy<.49)
    low=(rel<-1.)&(dep<25.)
    def pack(mask):
        j,i=np.nonzero(good&mask)
        rays3d=rays[j,i].astype('f')*dep[j,i,None]
        basis=np.array([[math.sin(h),-math.cos(h),0.],bearing(h),[0.,0.,1.]],'f')
        return np.ascontiguousarray(np.column_stack([rays3d@basis.T,a[j,i]]),'f')
    return b,f,pack(high),pack(low)

from Field.sa_carriage import seed as road_height
from Field.sa_vision import angle,alignment,valid
import time

def compare(scene,full,eye,h,field,*,extent=8.,step=.80):
    """Try alternative viewpoints along a possible longitudinal slide.
    Compare non-ground points only, and allow small yaw and height corrections.
    Neither the steering history nor a motion model chooses the winning viewpoint.
    """
    tic=time.perf_counter()
    d=np.arange(-round(extent/step),round(extent/step)+1)*step
    points=eye+d[:,None]*bearing(h)
    z=road_height(scene,points,h)
    if not np.isfinite(z[len(z)//2])or abs(z[len(z)//2]-eye[2])>.25:return
    heights=z-z[len(z)//2]
    points[:,2]+=np.where(np.isfinite(heights),heights,0.)
    table=[]
    variants=np.array(np.meshgrid([-.08,0.,.08],[-.10,0.,.10],[-.008,0.,.008]),'f').reshape(3,-1).T
    vectors=np.zeros((len(variants),4),'f')
    vectors[:,[0,2,3]]=variants
    for i,point in enumerate(points):
        if not np.isfinite(z[i])or abs(heights[i])>abs(d[i])*.28+.095:continue
        obs,f,objects,_=scene_parts(scene,full,point,h,field,w=352)
        if len(objects)<350:continue
        trial=score(obs,objects,f,vectors)
        k=int(trial.argmax())
        table.append((float(trial[k]),i,k,len(objects)))
    if not any(d[i]==0. for _,i,_,_ in table)or len(table)<6:return
    rank=sorted(table,reverse=True)
    quality,i,k,count=rank[0]
    peak=float(d[i])
    rivals=[s for s,j,_,_ in rank[1:]if abs(d[j]-peak)>2.]
    if not rivals:return
    central=next(s for s,j,_,_ in table if d[j]==0.)
    return dict(shift=round(peak,4),quality=round(quality,4),centre=round(central,4),
                gap=round(quality-max(rivals),4),offset=[round(float(g),5)for g in vectors[k]],
                support=count,scanned=len(rank),dz=round(float(heights[i]),4),
                seconds=round(time.perf_counter()-tic,4))

def verdict(study):
    if not study:return 'insufficient'
    if any(not math.isfinite(study[k])for k in ('quality','centre','gap','shift')):return 'insufficient'
    if study['quality']<.305 or study['gap']<.018:return 'ambiguous'
    if abs(study['shift'])>1.3:return 'displaced'
    if study['centre']<.27 or study['quality']-study['centre']>.065:return 'ambiguous'
    return 'anchored'

def confirm(scene,full,eye,h,prior,old_h,*,extent=8.):
    """Confirm non-ground agreement. A fresh second view is still required by the caller."""
    frame,field=full
    check=compare(scene,frame,eye,h,field,extent=extent)
    state=verdict(check)
    info=dict(state=state,comparison=check)
    if state=='anchored':return (eye,h),info
    if state!='displaced' or check['gap']<.042:return None,info
    # Only refine a short possible coast. Long slides, large changes
    # of heading and more than a short reverse are still hard stops.
    x,_,dz,dh=check['offset']
    p=eye+check['shift']*bearing(h)+x*bearing(h-math.pi/2)
    p[2]+=check['dz']+dz
    az=angle(h+dh)
    if np.linalg.norm(p[:2]-prior[:2])>8. or abs(angle(az-old_h))>.38:return None,info
    if (p-prior)@bearing(old_h)<-.62:return None,info
    from Field.sa_wide import forward,OPTICS
    if abs(field-OPTICS[1][0])>.01:return None,info
    middle=forward(frame,1,True)
    for w in (256,304,352,480):
        if w<480:r=alignment(scene,middle,p,az,TILT,w)
        else:r=alignment(scene,frame,p,az,TILT,w,field=field)
        if not valid(r,False):return None,info
        shift=r['shift']
        if abs(shift[4])>.022 or np.linalg.norm(shift[:3])>.82:return None,info
        p=p+np.asarray(shift[:3])
        az=angle(az+shift[3])
    if not valid(r,True)or np.linalg.norm(shift[:3])>.095 or r['sectors']<3:return None,info
    if np.linalg.norm(p[:2]-prior[:2])>8. or (p-prior)@bearing(old_h)<-.45:return None,info
    repeat=compare(scene,frame,p,az,field,extent=extent)
    info.update(refit=repeat,inliers=r['inliers'])
    if verdict(repeat)!='anchored':return None,info
    info['state']='corrected'
    return (p,az),info
