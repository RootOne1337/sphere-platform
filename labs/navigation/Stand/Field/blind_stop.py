"""Loss of vision must request a sustained stop. No pose injection or teleport to a goal."""
from Field.stress import run_trial,Blackout
from Field.visride import drive,CameraOnBike
from Field import *

class BlindBike(CameraOnBike):
    def clock(self,now):
        super().clock(now)
        self.time=now
    def pixels(self,offset):
        return None if getattr(self,'time',0.)>=12. else super().pixels(offset)

def check(name):
    t=np.load(RUNS/(name+'.npz'))['pose']
    r=read(RUNS/(name+'.json'))
    u=np.load(RUNS/(name+'-observations.npz'))['events']
    since=u[u[:,1]==0,0].min()
    index=t[:,0]>=since
    part=t[index]
    stops=np.flatnonzero(part[:,5]==0.)
    found=len(stops)and(t[-1,0]-part[stops[0],0]>=.33)and np.max(t[-8:,5])==0.
    q=dict(id=name,trace=r['trace']['sha256'],result=r['result'],verified=bool(found),
          finalSpeed=scale(t[-1,5]),fromSpeed=scale(part[0,5]),metres=scale(t[-1,7]-part[0,7]),
          delay=scale(part[stops[0],0]-since)if len(stops)else None,disabledAt=scale(since),
          heldFor=scale(t[-1,0]-part[stops[0],0])if len(stops)else None,
          initial=[scale(v)for v in part[0,:8]],terminal=[scale(v)for v in t[-1,:8]])
    if r['result']!='lost_visual'or not found:raise ValueError(q)
    print(q,flush=True)
    return q
if __name__=='__main__':
    run_trial('open-lake-10','day','safe-stop-foot',seed=812,duration=25,camera_factory=Blackout)
    drive('dock-0','day','safe-stop-ride',seed=612,seconds=25,camera_factory=BlindBike)
    save('stop',[check('safe-stop-'+key)for key in ('foot','ride')])
