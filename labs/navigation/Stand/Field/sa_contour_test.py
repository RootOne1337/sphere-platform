"""Calibrate geometric separation on previously disclosed refusals. No blind results here."""
from Field import *
from Field.sa_contour import inspect
from Field.sa_wide import raw_sweep
from Field.sa_sweep import packet
from Field.sa_separation import competition
from Field.sa_split_mesh import SplitRays,closing
import psutil,cv2

def controls(name,p):
    x=np.array(p['eye'])
    phi=p['heading']
    for i,(delta,yaw)in enumerate(((0.,0.),(.85,0.),(-3.2,0.),(0.,.062),(0.,-.13))):
        h=phi+(i%2)*.8
        yield i,dict(eye=(x+delta*np.array([math.cos(h),math.sin(h),0.])).tolist(),heading=phi+yaw,pitch=p['pitch'])

def trial(label,source):
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    cases=read(RESULTS/f'summary-sa-post-{source}.json')['cases']
    evidence=[]
    with closing(SplitRays(threads=3))as scene:
        for record in cases:
            if record['stage']not in ('independent proof','similar area'):continue
            name=record['id'];d=record['decision']
            sw,_=raw_sweep(*packet(name),1)
            p=d['test']
            cmp=d.get('translations')or competition(scene,sw,p)
            measures=[]
            for j,test in controls(name,p):
                started=time.perf_counter()
                q=inspect(scene,sw,test)
                measures.append(dict(case=j,score=q,seconds=scale(time.perf_counter()-started)))
            evidence.append(dict(id=name,shifts=measures,comparison=cmp))
            print(name,[a['score'].get('all',{}).get('lift')for a in measures],flush=True)
    save('sa-contour-'+label,dict(scope='Known positions and synthetic pose offsets for calibration only.',source=source,cases=evidence))

if __name__=='__main__':trial(*sys.argv[1:])
