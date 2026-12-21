"""Short tracks in the actual images with metric depths from the prior accepted pose."""
from Field.sa_vision import gray,angle,valid,expose,bearing
from Field.sa_strip_ncc import TILT,stretch
from Field.refine import rays_from_matches,fit
from Field import np,math,scale
import cv2


def prep(frame,w):
    g=gray(cv2.resize(frame,(w,w*9//16),interpolation=cv2.INTER_AREA))
    return np.clip(128.+stretch(g)*49,0.,255.).astype('uint8')


def geometry(scene,eye,h,field,im,w):
    height=w*9//16
    f=.5*w/math.tan(math.radians(field/2.))
    _,dep,rays=scene.view(eye,h,TILT,w=w,h=height,focal=f)
    edge=cv2.dilate(dep,None)-cv2.erode(dep,None)
    yy,xx=np.ogrid[:height,:w]
    q=abs((xx+.5)/w-.5)
    v=(yy+.5)/height
    ok=(dep>2.1)&(dep<106.)&(edge<.155*dep)
    ok&=(q<.47)&(v>.055)&(v<.87)&((v<.42)|(q>.26))
    a=prep(im,w)
    key=cv2.goodFeaturesToTrack(a,820,.009,5,mask=ok.astype('u1')*255,blockSize=5)
    if key is None or len(key)<60:return
    points=key[:,0]
    x,y=points.astype(int).T
    xyz=rays[y,x].astype(float)*dep[y,x,None]
    return a,points,xyz,f


def project(delta,h,f,w,height):
    along=delta@bearing(h)
    lateral=delta@bearing(h-math.pi*.5)
    z=delta[:,2]
    depth=math.cos(TILT)*along+math.sin(TILT)*z
    vertical=math.sin(TILT)*along-math.cos(TILT)*z
    uv=np.c_[.5*(w-1)+f*lateral/np.maximum(depth,.2),.5*(height-1)+f*vertical/np.maximum(depth,.2)]
    return uv.astype('f'),depth


def follow(src,current,previous,p,h):
    if not src:return
    old,points,xyz,f=src
    height,w=old.shape
    predicted,depth=project(xyz+previous-p,h,f,w,height)
    q=(depth>1.)&(predicted[:,0]>6)&(predicted[:,0]<w-6)&(predicted[:,1]>6)&(predicted[:,1]<height-6)
    if q.sum()<60:return
    x=points[q].copy()
    y=predicted[q].copy()
    mask=xyz[q]
    pars=dict(winSize=(17,17),maxLevel=2,criteria=(3,18,.024),flags=cv2.OPTFLOW_USE_INITIAL_FLOW)
    uv,good,err=cv2.calcOpticalFlowPyrLK(old,current,x,y,**pars)
    inv,back,_=cv2.calcOpticalFlowPyrLK(current,old,uv,x.copy(),**pars)
    ok=(good[:,0]>0)&(back[:,0]>0)&(err[:,0]<40.)&(np.linalg.norm(inv-x,axis=1)<.86)
    ok&=np.linalg.norm(uv-predicted[q],axis=1)<w*.085
    if ok.sum()<40:return
    uv=uv[ok]
    pts=mask[ok]+previous[None,:]
    delta=np.zeros(5)
    row=None
    for _ in range(2):
        part=rays_from_matches(pts-p,uv,h,TILT,w,height,f,0)
        row=fit([part],nearest=.85)
        if not row:return
        shift=np.array(row['shift'])
        if np.linalg.norm(shift[:3])>.8 or abs(shift[3])>.125 or abs(shift[4])>.034:return
        p=p+shift[:3];h=angle(h+shift[3]);delta+=shift
    return p,h,row,delta
