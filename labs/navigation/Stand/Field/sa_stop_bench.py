"""Replay parked frames without using the offline observer in the pose decision."""
from Field.sa_shuttle import NATIVE,CACHE,local,Arc,closing,SOURCE,bearing,cv2,angle
from Field import read,save,digest,scale,xy,np,math,RESULTS
from Field.sa_wide import OPTICS
from Field.sa_road_joint import confirm
from Field.sa_strip_ncc import preload
import psutil
import sys

GROUPS={'development':('horizon','fargo'),'check':('af','aj','al','l'),'difficult':('ac','ak')}


def views(name,rows,offset):
    source=NATIVE/f'{name}.webm'
    # The replay captures a stationary frame after the last inspection,
    # including a longer settle at the final unmatched stop.
    targets=[r['inspection'][-1]['t']+(.14 if r['inspection'][-1].get('eye')else 1.24)for r in rows]
    buf=[]
    cap=cv2.VideoCapture(str(source),cv2.CAP_FFMPEG,[cv2.CAP_PROP_N_THREADS,2])
    if not cap.isOpened():raise RuntimeError('No local reference')
    try:
        while len(buf)<len(rows)and cap.grab():
            t=cap.get(cv2.CAP_PROP_POS_MSEC)/1000.+offset
            if t<targets[len(buf)]:continue
            ok,im=cap.retrieve()
            if not ok:break
            buf.append((t,cv2.resize(im,(896,504),interpolation=cv2.INTER_AREA)))
    finally:cap.release()
    return buf


def decision(row,im):
    prior=np.asarray(row['eye'])
    start=row['yaw']
    end=row['inspection'][-1]
    eye=np.array(end.get('eye')or row['eye'])
    heading=end.get('heading',start)
    line=Arc([prior.tolist(),(prior+12.*bearing(start)).tolist()])
    with closing(local(line,threads=2))as scene:
        estimate,meta=confirm(scene,(im,OPTICS[1][0]),eye,heading,prior,start)
    return dict(candidate=eye.tolist(),estimated=estimate[0].tolist() if estimate else None,
                heading=scale(estimate[1])if estimate else None,controller=end['state'],**meta)


def measure(name):
    source=NATIVE/f'{name}.json'
    raw=read(source)
    rows=[r for r in raw['rows']if r.get('inspection')]
    meta=read(RESULTS/f'summary-sa-{name}.json')
    offset=meta['duration']-meta['video']['duration']
    if not -.1<=offset<=4. or abs(offset-raw['foot'][0]['t'])>.5:
        raise ValueError(f'Cannot synchronise original recording {name}')
    images=views(name,rows,offset)
    answers=[dict(name=name,at=scale(t),**decision(r,im))for r,(t,im)in zip(rows,images)]
    # Only now read the reference positions and headings.
    s=np.array(raw['skeleton'])
    for a in answers:
        u=s[np.argmin(abs(s[:,0]-a['at']))]
        goal=u[13:16]
        a.update(referenceLag=scale(abs(u[0]-a['at'])),before=scale(xy(goal,a['candidate'])))
        if a['estimated']is not None:
            e=xy(goal,a['estimated'])
            h=abs(angle(math.atan2(u[17],u[16])-a['heading']))
            a.update(error=scale(e),degrees=scale(math.degrees(h)),ok=bool(e<=.5 and h<.0524))
        print('STOP',name,a['at'],a['state'],a['before'],a.get('error'),a.get('degrees'),a['seconds'],flush=True)
    return dict(source=digest(source),offset=scale(offset),expected=len(rows),frames=len(answers),answers=answers)


def study(tag):
    cv2.setNumThreads(1)
    p=psutil.Process()
    p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    p.cpu_affinity(p.cpu_affinity()[-4:])
    preload()
    sources={}
    for name in GROUPS[tag]:
        sources[name]=measure('delivery-'+name)
    rows=[a for f in sources.values()for a in f['answers']]
    counts=dict(stops=sum(x['expected']for x in sources.values()),frames=len(rows),
                confirmed=sum(q.get('ok',False)for q in rows),wrong=sum(q.get('ok')is False for q in rows),
                refused=sum('ok'not in q for q in rows))
    print(tag,counts,flush=True)
    save('sa-stops-'+tag+'-sync',dict(counts=counts,sources=sources,
        code={q:digest(SOURCE/q)for q in ('sa_road_joint.py','sa_road_witness.py','sa_stop_bench.py')},
        limits='Compressed offline videos at stationary inspections. Input is the original visual hypothesis and its preceding estimate. No new actuation. Tolerance 0.5 m and 3 degrees.'))


if __name__=='__main__':study(sys.argv[1])
