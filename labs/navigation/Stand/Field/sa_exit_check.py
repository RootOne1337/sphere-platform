"""Paired images after dismount. Only the archived camera and rider estimate are inputs."""
from Field.sa_shuttle import *
from Field.sa_transfers import relock_on_foot,right
import psutil


def compare(name):
    source=NATIVE/f'{name}-exit.jpg'
    frame=cv2.imread(str(source))
    trip=read(NATIVE/f'{name}.json')
    start=trip['stopped']
    pos=np.array(start['eye'])
    yaw=start['yaw']
    line=Arc([pos.tolist(),(pos+12*bearing(yaw)).tolist()])
    rows=[]
    with closing(local(line,threads=2))as scene:
        for i,offset in enumerate([np.zeros(3),np.zeros(3),5.5*right(yaw),-5.5*bearing(yaw)]):
            v,info=relock_on_foot(scene,frame,pos+offset,yaw,midpoints=i>0)
            rows.append(dict(mode=('baseline','extended','side','behind')[i],accepted=v is not None,
                        eye=v.eye.tolist()if v else None,az=scale(v.yaw)if v else None,
                        midpoint=info.get('midpoint',False),seconds=info['elapsed'],context=[t['context']for t in info['attempts']if t.get('context')]))
    # A fixture records the actor's head separately for evaluation only.
    s=np.array(trip['skeleton'])
    t=trip['dismount']+3.18
    u=s[np.argmin(abs(s[:,0]-t))]
    if u[11]!=0:raise ValueError('Reference is still seated')
    for j,q in enumerate(rows):
        if q['accepted']:
            e=xy(u[13:16],q['eye'])
            a=abs(angle(math.atan2(u[17],u[16])-q['az']))
            q.update(error=scale(e),degrees=scale(math.degrees(a)),correct=bool(e<=.25 and a<math.radians(3.) and j<2))
    print(name,[q.get('error')for q in rows],flush=True)
    return dict(name=name,frame=digest(source),rows=rows)


def check():
    cv2.setNumThreads(1)
    p=psutil.Process()
    p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    p.cpu_affinity(p.cpu_affinity()[-3:])
    labels='a aa ab ad af aj al am c i l northday o p w x'.split()
    trials=[compare('delivery-'+n)for n in labels]
    out={}
    for i,mode in enumerate(('baseline','extended','side','behind')):
        r=[v['rows'][i]for v in trials]
        out[mode]=dict(accepted=sum(q['accepted']for q in r),wrong=sum(q.get('correct')is False for q in r))
    print('Exit',out,flush=True)
    save('sa-exit-scenes-joint',dict(context=digest(SOURCE/'sa_foot_witness.py'),method=digest(SOURCE/'sa_transfers.py'),summary=out,rows=trials,
        limits='16 offline stills, including the development case. Two deliberately inconsistent rider positions per still. A new motion command requires an additional live observation for the new midpoint.'))


if __name__=='__main__':check()
