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
