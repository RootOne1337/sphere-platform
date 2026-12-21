"""Directional structure for a unique stationary pose in poor light.
The shape check never proposes a displacement or overrides a competing camera.
"""
import math
import time
import numpy as np
from Field import xy,scale
from Field.sa_vision import alignment,valid,angle,bearing
from Field.sa_bike import TILT
from Field.sa_normals import normals
from Field.sa_road_joint import confirm as primary,road_height


def edges(scene,frame,p,h,field):
    # Compare edge normals at the predicted position against six off-edge
    # controls. Squared alignment is unchanged by a contrast reversal.
    f=320/math.tan(math.radians(field/2.))
    sample=normals(scene,p,h,TILT,f,frame,0,640)
    if not sample:return
    rays,_,scores,_,_=sample
    high=rays[:,2]>-1.10
    out=[]
    for keep in (high,~high):
        z=scores[keep]
        if len(z)<45:return
        gap=z[:,0]-z[:,1:].mean(-1)
        if not np.all(np.isfinite(gap)):return
        out.append(dict(points=len(z),hits=int((gap>.41).sum()),gap=scale(gap.mean())))
    return out


def distinctive(bands):
    if not bands:return False
    top,bottom=bands
    return (top['points']>=50 and top['hits']>=30 and top['gap']>.08 and
            bottom['points']>=78 and bottom['hits']>=50 and bottom['gap']>.15)


def stable(scene,frame,field,eye,h):
    p=eye.copy()
    az=h
    # The estimator operates on the full seated view here. One low
    # resolution fit can lose a narrow object to resampling. Keep two
    # independent resolutions and reject contradictory strong geometry.
    votes=0
    for w in (480,576,640):
        item=alignment(scene,frame,p,az,TILT,w,field=field)
        if not valid(item,True)or item['sectors']<3:continue
        correction=np.asarray(item['shift'])
        limit=.155 if not votes else .075
        if np.linalg.norm(correction[:3])>limit or abs(correction[3])>.014 or abs(correction[4])>.012:return
        p+=correction[:3]
        az=angle(az+correction[3])
        votes+=1
    if votes>=2 and xy(p,eye)<.17:return p,az


def competing(scene,frame,field,p,h):
    offsets=np.r_[np.arange(-6.,-1.7,.6),np.arange(1.8,10.81,.6)]
    points=p+offsets[:,None]*bearing(h)
    z=road_height(scene,np.vstack((points,p)),h)
    if not np.isfinite(z[-1])or abs(p[2]-z[-1])>.25:return 'height'
    points[:,2]+=z[:-1]-z[-1]
    tested=0
    for other in points:
        if not np.isfinite(other).all():continue
        tested+=1
        az=h
        for w in (336,416,480):
            r=alignment(scene,frame,other,az,TILT,w,field=field)
            if not valid(r,w==480):break
            dx=np.asarray(r['shift'])
            other+=dx[:3]
            az=angle(az+dx[3])
        else:
            if xy(other,p)>1.35:return 'rival'
    return 'unique'if tested>=10 else 'missing'


def confirm(scene,full,eye,h,prior,old_h):
    start=time.perf_counter()
    result,info=primary(scene,full,eye,h,prior,old_h)
    if result is not None:return result,info
    if info['state']not in ('weak','outside','insufficient')or len(info['alternatives'])>1:return None,info
    if any(abs(q['shift'])>.40 for q in info['alternatives']):return None,info
    if xy(eye,prior)>5.75 or (eye-prior)@bearing(old_h)<-.45 or abs(angle(h-old_h))>.82:return None,info
    frame,field=full
    position=stable(scene,frame,field,eye,h)
    if not position:return None,info
    p,az=position
    if xy(p,prior)>5.75 or (p-prior)@bearing(old_h)<-.45:return None,info
    evidence=edges(scene,frame,p,az,field)
    info.update(edges=evidence)
    if not distinctive(evidence):return None,info
    decision=competing(scene,frame,field,p,az)
    info.update(wide=decision,seconds=scale(time.perf_counter()-start))
    if decision!='unique':return None,info
    info.update(previous=info['state'],state='shape')
    return (p,az),info
