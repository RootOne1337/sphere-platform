"""Paired offsets to a parked candidate and to its preceding accepted estimate."""
from Field import *
from Field.sa_shuttle import local,closing,NATIVE,Arc,bearing
from Field.sa_strip_ncc import preload,cv2
from Field.sa_stop_shapes import cached
from Field.sa_stop_bench import GROUPS
from Field.sa_road_shapes import confirm,road_height

def study():
    preload()
    cv2.setNumThreads(1)
    tests=[]
    for short in GROUPS['check']+GROUPS['difficult']+('horizon',):
     name='delivery-'+short
     raw=read(NATIVE/f'{name}.json')
     rows=[r for r in raw['rows']if r.get('inspection')]
     meta=read(RESULTS/f'summary-sa-{name}.json')
     shots=cached(name,rows,meta['duration']-meta['video']['duration'])
     for idx,(q,(t,im))in enumerate(zip(rows,shots)):
        prior=np.asarray(q['eye']);hh=q['yaw']
        u=q['inspection'][-1]
        eye=np.array(u['eye']);h=u['heading']
        line=Arc([prior.tolist(),(prior+12*bearing(hh)).tolist()])
        with closing(local(line,threads=2))as scene:
         for step in (-4.64,4.64):
            off=step*bearing(h)
            qpos=eye+off
            hhgt=road_height(scene,[eye,qpos],h)
            if np.isfinite(hhgt).all():off[2]=hhgt[1]-hhgt[0]
            r,info=confirm(scene,(im,114.61),eye+off,h,prior+off,hh)
            a=dict(name=short,index=idx,step=step,state=info['state'],when=t,estimate=r[0].tolist()if r else None)
            if r:
                s=np.asarray(raw['skeleton']);goal=s[np.argmin(abs(s[:,0]-t)),13:16]
                a.update(error=scale(xy(goal,r[0])),degrees=scale(abs(math.degrees(angle(h-r[1])))),info=info)
            tests.append(a)
            print('ALIAS',short,idx,step,info['state'],a.get('error'),flush=True)
    print('COMPLETE',len(tests),sum(r['estimate']is not None for r in tests),sum(r.get('error',0.)>.5 for r in tests))
    save('sa-stops-adjacent',dict(rows=tests,method=digest(SOURCE/'sa_road_shapes.py'),limits='Offset prior and stationary estimate by the same road interval in both directions. A corrected position is graded against the stationary offline observer.'))


if __name__=='__main__':study()
