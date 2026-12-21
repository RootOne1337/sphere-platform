"""Calibrate Android focal length on the final accepted opening image, without later frames."""
from Field import angle,limit,scale
from Field.refine import gray,measure,unit
from Field.sa_client import clip_pose,expose,credible
from Field.sa_structures import stable
import numpy as np
import cv2,math,time


def camera_system(matches,heading,pitch):
    points,observed,right,_=matches
    if len(points)<120:return
    distance=np.linalg.norm(points,axis=1)
    tangent=unit(np.cross([0.,0.,1.],observed))
    basis=np.stack((tangent,np.cross(tangent,observed)),axis=1)
    front=np.array([math.cos(heading)*math.cos(pitch),math.sin(heading)*math.cos(pitch),math.sin(pitch)])
    cosine=observed@front
    A=np.empty((len(points),2,6))
    A[:,:,:3]=basis/distance[:,None,None]
    A[:,:,3]=np.einsum('ijk,ik->ij',basis,np.cross([0.,0.,1.],observed))
    A[:,:,4]=np.einsum('ijk,ik->ij',basis,np.cross(right,observed))
    # d(normalized ray)/d(log f) projected into the two tangent directions.
    A[:,:,5]=(basis@front)*cosine[:,None]
    b=np.einsum('ijk,ik->ij',basis,points)/distance[:,None]
    return A,b


def solve(system,held,variable):
    A,b=system
    k=6 if variable else 5
    a=A[~held,:,:k].reshape(-1,k)
    rhs=b[~held].ravel()
    weight=np.ones(len(rhs))
    for cutoff in (.02,.009,.006,.004,.0028,.0022):
        weighted=a*weight[:,None]
        delta=np.linalg.solve(weighted.T@a+np.diag([.01,.01,.3,.04,1.,.5][:k]),weighted.T@rhs)
        err=np.linalg.norm((a@delta-rhs).reshape(-1,2),axis=1)
        weight=np.repeat((1+(err/cutoff)**2)**-1.6,2)
    error=np.linalg.norm(A[held,:,:k]@delta-b[held],axis=1)
    return delta,float(np.mean(np.minimum(error,.0075))*201.)


def observe(scene,im,eye,h,p,f,cy=170.5):
    w=480
    rgb,depth,rays=scene.view(eye,h,p,w=w,h=270,focal=f*.75)
    g=gray(cv2.resize(im,(w,270),interpolation=cv2.INTER_AREA))
    raw=cv2.warpAffine(g,np.float32([[1,0,-.075],[0,1,(179.5-cy)*.75]]),(w,270),
                       flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    pair=measure(gray(rgb),expose(raw),depth,rays,h,p,w,.75*f,0)
    return camera_system(pair,h,p) if pair else None

def candidate(system,f):
    if system is None:return None
    samples=[]
    for parity in (0,1):
        held=np.arange(len(system[0]))%2==parity
        delta,test=solve(system,held,True)
        before=solve(system,held,False)[1]
        if before<.05 or test>.95*before or abs(delta[5])>.016:return None
        samples.append([f*math.exp(delta[5]),test/before])
    if abs(samples[0][0]-samples[1][0])>.65:return None
    return float(np.mean([x[0]for x in samples])),samples


def calibrate(scene,im,seed):
    start=time.perf_counter()
    f=seed['focal']
    note=dict(original=f,chosen=f,reason='seed')
    def finish(cause):
        note.update(seconds=scale(time.perf_counter()-start),reason=cause)
        return note
    x=clip_pose(scene,im,seed['eye'],seed['az'],seed['pitch'],focal=f)
    if not (credible(x)or stable(x)):return finish('anchor')
    system=observe(scene,im,np.array(x['eye']),x['az'],x['pitch'],f)
    guess=candidate(system,f)
    if guess is None:return finish('no agreement')
    value,halves=guess
    note.update(halves=halves)
    trial=clip_pose(scene,im,seed['eye'],seed['az'],seed['pitch'],focal=value)
    if not (credible(trial)or stable(trial)):return finish('unconfirmed')
    if math.dist(seed['eye'],trial['eye'])>.12 or abs(angle(seed['az']-trial['az']))>.022:return finish('jump')
    a=x['trace'][-1]
    b=trial['trace'][-1]
    if b['residual']>.95*a['residual']or b['inliers']<.92*a['inliers']:return finish('no gain')
    note.update(chosen=value,prior=a['residual'],residual=b['residual'])
    return finish('calibrated')
