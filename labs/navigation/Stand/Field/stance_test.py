"""Paired kinematic checks on the same recorded poses at the native tick rate."""
from Field.gait import *
from Field.stance import intervals

CASES=[('visual-city-day',541.),('visual-steppe-fog',487.),('live-block-2-6-fog',532.),
       ('live-block-1-10-day',604.),('live-block-14-4-night',None)]

def measure(frames):
    feet=np.array([v['feet']for v in frames])
    yaw=np.array([v['heading']for v in frames])
    v=np.array([v['v']for v in frames])
    turn=np.array([v['turn']for v in frames])
    still=np.zeros(len(v),bool)
    for i,j in intervals((v<.04)&(np.abs(turn)<.055)):still[i:j]=True
    contact=(feet[:,:,5]==0.)|(feet[:,:,5]==1.)
    separation=np.linalg.norm(feet[:,0,:2]-feet[:,1,:2],axis=1)
    vel=np.linalg.norm(np.diff(feet[:,:,:3],axis=0),axis=-1)*30.
    forward,right=directions(yaw)
    side=np.sum((feet[:,1,:2]-feet[:,0,:2])*right,axis=1)
    camera,aim=[np.array([v[key]for v in frames])for key in ('camera','aim')]
    position=np.array([v['pos']for v in frames])
    velocity=np.diff(camera,axis=0)*30.
    look=aim-camera
    h=np.unwrap(np.arctan2(look[:,1],look[:,0]))
    pitch=np.arctan2(look[:,2],np.linalg.norm(look[:,:2],axis=1))
    w=np.degrees(np.diff(np.c_[h,pitch],axis=0))*30.
    speed=np.linalg.norm(velocity,axis=1)
    standing=contact[1:]&contact[:-1]
    result=dict(frames=len(v),rest=int(still.sum()),unplanted=int(((~contact.all(1))&still).sum()),
            airtime=int((~contact.any(1)).sum()),footSeparation=stats(separation),side=stats(side),
            maxDrift=float(np.max(vel[standing],initial=0)/30),maxSwingSpeed=scale(vel.max()),
            restReach=scale(np.max(np.linalg.norm(feet[still,:,:2]-position[still,None,:2],axis=-1),initial=0)),
            cameraSpeed=stats(speed),cameraAngle=stats(np.linalg.norm(w,axis=1)),
            cameraAcceleration=stats(np.linalg.norm(np.diff(velocity,axis=0)*30.,axis=1)),
            cameraChange=stats(np.linalg.norm(np.diff(w,axis=0),axis=1)))
    return result

def test():
    out=[]
    for n,t in CASES:
        if t is None:
            t=round(float(read(RUNS/(n+'.json'))['visits'][1][1]))-6
        label=dict(id=n,time=t)
        for key in ('previous','settle'):
            frames,meta=clip(n,t,13.,settle=key=='settle')
            m=measure(frames);m.update(reach=meta['minimumBoom'],floor=meta['floor'])
            label[key]=m
            print(n,key,'float',m['unplanted'],m['rest'],'reach',m['restReach'],'side',m['side']['min'],
                 'speed',m['maxSwingSpeed'],'camera',m['cameraAngle']['max'],m['cameraSpeed']['max'],m['reach'],flush=True)
        out.append(label)
    for row in out:
        m=row['settle']
        if m['unplanted']or m['airtime']or m['maxDrift']>.00001 or m['restReach']>.20 or m['side']['min']<.10:
            raise ValueError(f'Foot contact regression in {row["id"]}')
        if m['cameraAngle']['max']>82. or m['cameraSpeed']['max']>5.1:raise ValueError('Camera speed limit')
    save('stance',dict(version='stance-2',rate=30,cases=out))
if __name__=='__main__':test()
