"""Two observations of a stopped scooter from the full camera when fog hides the narrow field."""
from Field.sa_bike import Rider,TILT
from Field.sa_vision import alignment,valid,bearing
from Field import *

def wide_seat(scene,obs,point,facing):
    if obs is None:return
    img,field=obs
    # Search around a parked seat and along the longitudinal axis. The lens is behind
    # the wheel reference point and the parked vehicle can be slightly rotated.
    for offset in (-.16,.0,.16):
        for turn in (0.,-.08,.08,-.16,.16):
            p=np.array(point)+offset*bearing(facing)+[0.,0.,1.56]
            h=angle(facing+turn)
            for w in (288,336,416):
                r=alignment(scene,img,p,h,TILT,w,field=field)
                if not r or r['inliers']<30 or r['ratio']<.45 or r['residual']>.91:break
                d=np.asarray(r['shift'])
                if np.linalg.norm(d[:3])>.45 or abs(d[3])>.10 or abs(d[4])>.014:break
                if w>=336 and not valid(r,True):break
                p+=d[:3];h=angle(h+d[3])
            else:
                if np.linalg.norm(d[:3])>.056 or abs(d[3])>.01 or abs(p[2]-point[2]-1.56)>.22:continue
                if xy(p,point)>.52 or abs(angle(h-facing))>.25 or r['sectors']<3:continue
                return p,h,r

def ground_pose(scene,image,point,facing):
    """Treat the road graph as a proposal. Measure the floor beneath the parked scooter."""
    from Field.sa_carriage import seed
    centre=np.asarray(point,dtype='d')+[0.,0.,1.565]
    z=seed(scene,[centre],facing)[0]
    if not np.isfinite(z)or abs(z-centre[2])>.44:return
    centre[2]=z
    for side,turn in ((0.,0.),(0.,-.08),(0.,.08),(-.24,-.08),(.24,.08)):
        eye=centre+side*bearing(facing-math.pi*.5)
        yaw=angle(facing+turn)
        for i,w in enumerate((352,288,384)):
            r=alignment(scene,image,eye,yaw,TILT,w)
            if not valid(r,i!=0):break
            dx=np.asarray(r['shift'])
            if abs(dx[4])>.014 or np.linalg.norm(dx[:3])>.46:break
            eye=eye+dx[:3]
            yaw=angle(yaw+dx[3])
            if abs(eye[2]-z)>.14 or xy(eye,point)>.52 or abs(angle(yaw-facing))>.25:break
        else:
            if r['sectors']<3 or np.linalg.norm(dx[:3])>.060 or abs(dx[3])>.010:continue
            return eye,yaw,r

def ground_seat(page,cam,scene,image,point,facing,stamp,origin):
    proposal=ground_pose(scene,image,point,facing)
    if not proposal:return
    eye,yaw,first=proposal
    page.wait_for_timeout(114)
    t,im=cam.get()
    if not .105<=t-stamp<=2.5:return
    r=alignment(scene,im,eye,yaw,TILT,448)
    if not valid(r,True) or r['sectors']<3:return
    if np.linalg.norm(r['shift'][:3])>.075 or abs(r['shift'][3])>.014:return
    rider=Rider(scene,eye,yaw)
    if not rider.update(im,t-origin,set()):return
    if xy(rider.eye,eye)>.095 or abs(angle(rider.yaw-yaw))>.018:return
    rider.last.update(parked='wheel surface',firstInliers=first['inliers'],checkInliers=r['inliers'],
                      interval=scale(t-stamp),eyeHeightOverride=scale(eye[2]-point[2]-1.5))
    return rider

def stopped(cam,scene,origin,point,facing):
    proposal=wide_seat(scene,cam.observed,point,facing)
    if not proposal:return
    eye,yaw,first=proposal
    t,im=cam.get();full=cam.observed
    if full is None:return
    r=alignment(scene,full[0],eye,yaw,TILT,464,field=full[1])
    if not valid(r,True)or np.linalg.norm(r['shift'][:3])>.075 or abs(r['shift'][3])>.014:return
    rider=Rider(scene,eye,yaw)
    rider.prefer_wide=True
    if not rider.update(im,t-origin,set(),full):return
    if xy(rider.eye,eye)>.095 or abs(angle(rider.yaw-yaw))>.018:return
    rider.last.update(parked='wide',firstInliers=first['inliers'],checkInliers=r['inliers'])
    return rider
