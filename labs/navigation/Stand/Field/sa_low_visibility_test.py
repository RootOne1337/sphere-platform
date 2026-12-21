"""Checks for two adverse archived examples, separate from the sealed generalisation set."""
from Field.sa_landscape_test import *
from Field.sa_contour_replay import displaced
from Field.sa_sensors import poses

def run(tag):
    rows=[]
    with closing(SplitRays(threads=4))as scene:
        twins();volumes()
        for name in ('trial-a-22','trial-c-20','trial-a-06','trial-a-21','trial-b-21'):
            frames,times=packet(name)
            sw,cal=raw_sweep(frames,times,1)
            truth=poses([name])[0]
            if cal.get('interpolated'):
                assert not(set(np.flatnonzero([any(f is j for j in sw.original[0])for f in frames]))&set(cal['interpolated']))
                assert len(sw.original[0])+cal['bridged']==len(frames)
            first=dict(initial=dict(eye=truth[:3],heading=truth[3],score=0.))
            q=check(scene,sw,first)
            checks=displaced(scene,sw,q)
            false=sum(row['accepted']for row in checks)
            z=q['test']['checks'][-1]or{}
            info=dict(name=name,accepted=q['accept'],calibration=cal,checks=len(checks),false=false,
                     error=scale(xy(q['test']['eye'],truth[:3])),inliers=z.get('ratio'),residual=z.get('residual'),
                     twoScales=q.get('edgeScales'),detail=q.get('distinct'))
            rows.append(info)
            print(name,info['accepted'],info['detail'],info['residual'],false,flush=True)
    save('sa-low-vis-'+tag,dict(rows=rows,scope='Known-position proof sensitivity. No retrieval or time credit. Eight negative displacements per location.'))
    assert not any(v['false']for v in rows)

if __name__=='__main__':
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    run(sys.argv[1])
