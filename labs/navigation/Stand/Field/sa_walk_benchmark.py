"""Time the planner on the six long walking districts using only cached support."""
from Field import *
from Field.sa_walk_plan import solve
from Field.sa_long import walking_mesh,pavement
import cv2,psutil

class Static:
    def sample(self,*a):raise RuntimeError('Fresh mesh unexpectedly needed')

def check():
    source=HOME/'missions/walk-preview-v1.json'
    rows=[]
    with walking_mesh()as nav,pavement(nav)as surface:
        for q in read(source):
            start=q['spawn'][:3]
            tic=time.perf_counter()
            print('requested',q['name'],flush=True)
            arc,marks,info=solve(nav,surface,start,q['go'],scene=Static())
            seconds=scale(time.perf_counter()-tic)
            print('walk',q['name'],scale(arc.total),seconds,info.get('warm'),len(marks),flush=True)
            rows.append(dict(name=q['name'],seconds=seconds,steps=len(marks)-1,plan=info))
    save('sa-walk-catalog',dict(rows=rows,source=digest(source),
        static=digest(RESULTS/'summary-sa-walk-static-first.json'),
        limits='Stationary coordinate planner test only with the known start. No images, actor control or arrival.'))

if __name__=='__main__':
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    check()
