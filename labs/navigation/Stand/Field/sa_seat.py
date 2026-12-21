"""Pedestrian, seat transition, acceleration and braking with real input and a single head mount."""
from Field.sa_profile import *
from Field.sa_trial import protocol
import cv2

def run_mount(name):
    config,a=preset()
    script,b=scenario('seat',ride_start(8.7,.74),driver=(-.135,.94,-7.5))
    seq=[([],760),(['AltLeft','w'],int(7.10/1.56*1000)),([],480),(['f'],120),([],3460),
         (['w'],3240),([],540),(['s'],660),([],1280)]
    protocol(name,seq,overlay={**config,**script},bone=True)
    return inspect(name)

def film(p):
    reader=cv2.VideoCapture(str(p));stamps=[]
    width=int(reader.get(cv2.CAP_PROP_FRAME_WIDTH));height=int(reader.get(cv2.CAP_PROP_FRAME_HEIGHT))
    while reader.grab():stamps.append(reader.get(cv2.CAP_PROP_POS_MSEC))
    reader.release()
    if [width,height]!=[1920,1080]or len(stamps)<20 or np.diff(stamps).min()<0:raise ValueError('Bad capture')
    return dict(width=width,height=height,frames=len(stamps),duration=scale(stamps[-1]*.001),
                worstGapMs=scale(np.max(np.diff(stamps))),bytes=p.stat().st_size,sha256=digest(p))

def inspect(name):
    raw=read(NATIVE/(name+'.json'))
    data=np.array([r for r in raw['skeleton']if r[0]>=0])
    body=np.array([r for r in raw['body']if r[0]>=0])
    if len(body)<12 or len(data)<70:raise ValueError('Missing observer samples')
    foot=data[data[:,0]<next(t for t,k,x in raw['keys']if k=='w'and not x)]
    seat=data[data[:,11]==1]
    if len(foot)<12 or len(seat)<12 or max(foot[:,11]) or not np.all(body[body[:,0]>seat[0,0]+.5,7:9]==[1,462]):
        raise ValueError('Expected an on-foot start and a real scooter driver after the transition')
    if not np.all(data[:,[10,12]]):raise ValueError('Head camera lost its attachment')
    def motion(q):
        if (np.diff(q[:,1])<=0).any():raise ValueError('Invalid game clock')
        path=np.linalg.norm(np.diff(q[:,2:4],axis=0),axis=1)
        speed=path/(np.diff(q[:,1])*.001)
        return dict(samples=len(q),metres=scale(path.sum()),horizontalSpeedGameTime=stats(speed),
                    lensTravelMetres=scale(np.linalg.norm(np.diff(q[:,13:15],axis=0),axis=1).sum()))
    result=dict(mode='timed input only',walking=motion(foot),riding=motion(seat),model=462,allAttached=len(data),
         commandSeconds=raw['keys'],firstSeated=scale(seat[0,0]),finalSpeed=scale(xy(seat[-1,2:4],seat[-8,2:4])/
         ((seat[-1,1]-seat[-8,1])*.001)),video=film(NATIVE/(name+'.webm')))
    if result['walking']['metres']<5 or result['riding']['metres']<26 or result['riding']['lensTravelMetres']<25:
        raise ValueError('Incomplete physical movement')
    return result

if __name__=='__main__':
    save('sa-seat',inspect('native-seat-bone2') if '--recorded' in sys.argv else run_mount('recheck-seat'))
