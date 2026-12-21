"""Paired, sensor-only estimator experiment. Evaluation reads held positions after replay."""
from Field.sa_shuttle import snapshots,drive,assess,local,Rider,Arc,NATIVE,closing
from Field import *
from Field import sa_strip_ncc,sa_road_flow
import re,cv2,psutil

def run(tag,names):
    if not all(re.fullmatch('[a-z0-9-]+',n)for n in [tag,*names])or len(names)!=len(set(names)):raise ValueError('Input list')
    dest=RESULTS/f'summary-sa-flow-{tag}.json'
    if dest.exists():raise FileExistsError(dest)
    rows=[]
    sa_strip_ncc.preload()
    for name in names:
        data,images=snapshots(name)
        line=Arc(data['path'])
        answer={}
        with closing(local(line,threads=2))as scene:
            for setting,service in [('clock',sa_strip_ncc),('optical',sa_road_flow)]:
                class Camera(Rider):
                    strips=service
                answer[setting]=drive(Camera,line,scene,data['ticks'],images)
        result=dict(name=name,images=digest(NATIVE/f'{name}.npz'),commands=digest(NATIVE/f'{name}.json'),
                    observation=digest(NATIVE/f'{name}-score.json'),frames=len(images))
        for setting,trace in answer.items():
            r=assess(name,trace)
            r['adjustments']=sum('pavementFlow'in item for item in trace)
            result[setting]=r
            print(name,setting,r['valid'],r['samples'],r.get('error'),r['adjustments'],flush=True)
        rows.append(result)
    write(dest,dict(rows=rows,code={p:digest(SOURCE/p)for p in ('sa_bike.py','sa_road_flow.py','sa_flow_bench.py','sa_strip_ncc.py')},
        limits='Identical images, timestamps and keys. No steering feedback and no global start. Includes clock alignment error between the camera and the independent observer. Timing-sensitive fallback may vary between runs.'))

if __name__=='__main__':
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    run(sys.argv[1],sys.argv[2:])
