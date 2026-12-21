"""Perturb visually estimated parking poses before dismount, including two repeat scales."""
from Field.sa_shuttle import *
from Field.sa_transfers import relock_on_foot,right
import psutil


def challenge(name):
    source=NATIVE/f'{name}-exit.jpg'
    frame=cv2.imread(str(source))
    trip=read(NATIVE/f'{name}.json')
    start=trip['stopped']
    pos=np.array(start['eye'])
    yaw=start['yaw']
    line=Arc([pos.tolist(),(pos+12*bearing(yaw)).tolist()])
    rows=[]
    with closing(local(line,threads=2))as scene:
        for longitudinal,lateral,rotation in ((.1,-.12,.025),(-.1,.12,-.025),
                (-4.64,0.,0.),(4.64,0.,0.),(-5.36,0.,0.),(5.36,0.,0.),(0.,-4.64,0.),(0.,4.64,0.)):
            delta=longitudinal*bearing(yaw)+lateral*right(yaw)
            v,info=relock_on_foot(scene,frame,pos+delta,yaw+rotation,midpoints=True)
            rows.append(dict(offset=[longitudinal,lateral,rotation],control=bool(np.linalg.norm(delta)<.3),
                accepted=v is not None,eye=v.eye.tolist()if v else None,az=scale(v.yaw)if v else None,
                midpoint=info.get('midpoint',False),seconds=info['elapsed']))
    s=np.array(trip['skeleton'])
    u=s[np.argmin(abs(s[:,0]-trip['dismount']-3.18))]
    if u[11]!=0:raise ValueError('Reference is seated')
    for q in rows:
        if q['accepted']:
            e=xy(u[13:16],q['eye'])
            a=abs(angle(math.atan2(u[17],u[16])-q['az']))
            q.update(error=scale(e),degrees=scale(math.degrees(a)),correct=bool(e<=.25 and a<math.radians(3.) and q['control']))
    print(name,[q.get('error')for q in rows],flush=True)
    return dict(name=name,frame=digest(source),rows=rows)


def check():
    cv2.setNumThreads(1)
    p=psutil.Process()
    p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    p.cpu_affinity(p.cpu_affinity()[-3:])
    labels='a aa ab ad af aj al am c i l northday o p w x'.split()
    trials=[challenge('delivery-'+n)for n in labels]
    out={}
    for mode in ('control','mismatch'):
        r=[v for t in trials for v in t['rows']if v['control']==(mode=='control')]
        out[mode]=dict(queries=len(r),accepted=sum(q['accepted']for q in r),wrong=sum(q.get('correct')is False for q in r))
    print('Checks',out,flush=True)
    save('sa-exit-grid-joint',dict(method=digest(SOURCE/'sa_transfers.py'),context=digest(SOURCE/'sa_foot_witness.py'),
        summary=out,rows=trials,limits='16 known offline images. 32 small perturbations, 96 other positions. No live actuation.'))


if __name__=='__main__':check()
