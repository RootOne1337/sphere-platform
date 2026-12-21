"""Try braking hypotheses from the last visual fix, withholding measured positions."""
from Field.sa_stop_bench import *
import time
from Field import sa_stop_bench as baseline
from Field.sa_stop_shapes import cached
from Field.sa_brake_bands import estimate
from Field.sa_road_shapes import confirm as structural


def raw_decision(row,im):
    prior=np.asarray(row['eye'])
    start=row['yaw']
    first=row['inspection'][0]
    line=Arc([prior.tolist(),(prior+12.*bearing(start)).tolist()])
    args=(im,OPTICS[1][0])
    out=dict(candidate=prior.tolist(),estimated=None,state='unmatched')
    with closing(local(line,threads=2))as scene:
        tick=time.perf_counter()
        pose=estimate(scene,args,prior,start,first['yaw'],first['travel'])
        out['seconds']=scale(time.perf_counter()-tick)
        if pose is None:return out
        eye,h,diag=pose
        final,proof=structural(scene,args,eye,h,prior,start)
        out['seconds']=scale(time.perf_counter()-tick)
    out.update(hypothesis=diag,state=proof['state'],tested=proof['tests'])
    if final:
        out.update(estimated=final[0].tolist(),heading=scale(final[1]))
    return out


def evaluate(tag):
    cv2.setNumThreads(1)
    proc=psutil.Process()
    proc.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    proc.cpu_affinity(proc.cpu_affinity()[-3:])
    preload()
    baseline.decision=raw_decision
    baseline.views=cached
    sources={}
    for short in ['nightpath','midnight',*(name for group in GROUPS.values()for name in group)]:
        result=measure('delivery-'+short)
        sources[short]=result
    runs=[a for f in sources.values()for a in f['answers']]
    counts=dict(total=len(runs),passed=sum(q.get('ok',False)for q in runs),
                wrong=sum(q.get('ok')is False for q in runs),denied=sum('ok'not in q for q in runs))
    print('TEST',tag,counts,flush=True)
    save('sa-brake-'+tag,dict(counts=counts,sources=sources,method=digest(SOURCE/'sa_brake_bands.py'),
        limits='Known stops from earlier offline rides. Replays use last visual pose and first brake estimate. Reference only after determination. A second fresh frame and lane clearance are mandatory before any physical restart.'))


if __name__=='__main__':evaluate(sys.argv[1])
