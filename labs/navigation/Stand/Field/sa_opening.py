"""One-pass Android opening, with no archive angle trace and no coordinates.

Decode in timestamp order. No processing of frames after a decision contributes to it.
Media time is the earliest arrival. Each decode and motion estimation blocks subsequent
work. The scoring inputs never include a clip name or its position.
"""
from Field import *
from Field.archive import captures,sample,pair
from Field.sa_mobile_arc import calibrate
from Field.sa_mobile_global import locate,Fold,WorldRays,score_all,LAT
from Field.sa_arc_proof import bearings
from Field.sa_settle import frames_for
from contextlib import closing
import cv2,re

def select(arc,*,sector=False):
    if len(arc)<4:return []
    y=np.array([v[0]for v in arc])
    lo,hi=sorted([int(y.argmin()),int(y.argmax())])
    if hi-lo<3:return []
    z=y[lo:hi+1]
    count=min(9,1+round(np.ptp(z)/(6. if sector else 12.)))
    inds=np.unique(np.argmin(abs(z[None,:]-np.linspace(z[0],z[-1],count)[:,None]),axis=1))
    if len(inds)<4 or np.max(abs(np.diff(z[inds])))>62 or not bearings(np.radians(z[inds])):return []
    return [arc[lo+j]for j in inds]

def capture(frames,latest=6.9,target=86.,*,settle=False,sector=False):
    orb=cv2.ORB_create(750,scaleFactor=1.21,nlevels=7,edgeThreshold=19,fastThreshold=9)
    matcher=cv2.BFMatcher(cv2.NORM_HAMMING)
    previous=None;then=-1.;yaw=0.;peak=0.;arcs=0;seen=0
    busy=done=0.;best=[];arc=[];reason='short turn'
    while True:
        t0=time.perf_counter()
        try:j,t,im=next(frames)
        except StopIteration:break
        if t>latest:
            done=max(done,latest)
            break
        points,desc=orb.detectAndCompute(cv2.cvtColor(im,cv2.COLOR_BGR2GRAY),None)
        current=(np.array([pt.pt for pt in points]),desc)
        corr=pair(previous,current,matcher,201.)if previous is not None and t-then<.8 else None
        if corr is None:
            arc=[];arcs+=1;yaw=0.
        else:yaw-=math.degrees(cv2.Rodrigues(corr[0])[0].ravel()[1])
        previous=current;then=t;seen+=1
        arc=[r for r in arc if t-r[1]<=5.9]+[(yaw,t,j,im)]
        span=max(p[0]for p in arc)-min(p[0]for p in arc)
        peak=max(peak,span)
        if span>=(30. if sector else 59.):
            chosen=select(arc,sector=sector)
            if chosen and (not best or abs(chosen[-1][0]-chosen[0][0])>abs(best[-1][0]-best[0][0])):
                best=chosen
        cost=time.perf_counter()-t0
        busy+=cost;done=max(t,done)+cost
        if best and (abs(best[-1][0]-best[0][0])>=target or t-best[-1][1]>.58 or t>latest-.56):break
    extra=refocus=None
    if settle and best:
        tic=time.perf_counter()
        extra,refocus=frames.refine(best,orb,matcher)
        cost=time.perf_counter()-tic
        done+=cost;busy+=cost
    meta=dict(refocus=refocus,scanned=seen,last=scale(then),ready=scale(done),busy=scale(busy),segments=arcs,peak=scale(peak),
              frames=[r[2]for r in best],times=[scale(r[1])for r in best])
    if not best:return None,None,dict(meta,reason=reason)
    if done-best[-1][1]>1.:return None,None,dict(meta,reason='view already stale')
    images=[r[-1]for r in best]
    coarse=np.radians(np.array([r[0]for r in best])-best[0][0])
    try:sw,cal=calibrate(images,coarse)
    except ValueError as ex:return None,None,dict(meta,reason=str(ex))
    sw.client=images;sw.pitchByFrame=np.asarray(cal['pitch'])
    if extra is not None:sw.bracket=(images[0],extra,refocus)
    return sw,cal,meta

def run(tag,step=.165,latest=6.9,target=86.,*,settle=False):
    from Field.sa_twins import twins
    from Field.sa_solids import volumes
    if not re.fullmatch('[a-z0-9-]+',tag):raise ValueError('Tag')
    dest=RESULTS/f'summary-sa-opening-{tag}.json'
    traces=CACHE/f'mobile-opening-{tag}.json'
    if traces.exists()or dest.exists():raise FileExistsError(tag)
    started=time.perf_counter()
    bank=Fold()
    bank.evaluate(np.random.default_rng(202612).normal(size=(16,192)).astype('f'))
    events=[];detail=[]
    with closing(WorldRays())as scene:
        twins();volumes()
        score_all(np.zeros((1,5,8,3),'f'),np.ones((1,5,8),'f'),np.zeros((5,8,3),'f'),LAT[:5],1)
        init=scale(time.perf_counter()-started)
        for i,path in enumerate(captures()):
            src=digest(path)
            with frames_for(path,step,settle)as frames:
                sw,cal,info=capture(frames,latest,target,settle=settle)
            row=dict(index=i,source=src,**info,confirmed=False,timely=False)
            if sw:
                start=time.perf_counter()
                record,_=locate(scene,bank,sw,cal,0.)
                runtime=time.perf_counter()-start
                elapsed=scale(info['ready']+cal['seconds']+runtime)
                fix=record['proof']['fix']
                row.update(coverage=cal['coverage'],calibration=cal['seconds'],map=scale(runtime),fix=fix,
                           confirmed=bool(fix),timely=bool(fix and elapsed<=10.),elapsed=elapsed)
                if not fix:row.update(reason='unconfirmed')
                detail.append(dict(index=i,record=record,calibration=cal))
            events.append(row)
            print(i,info['peak'],info['ready'],row.get('elapsed'),row.get('reason')or row.get('fix'),flush=True)
    write(traces,detail)
    report=dict(count=len(events),able=len(detail),confirmed=sum(r['confirmed']for r in events),timely=sum(r['timely']for r in events),
        warmUp=init,step=step,latest=latest,target=target,settle=settle,observations=events,evidence=digest(traces),permitMotion=False,
        scope='Original Android recordings, ordered replay. Media time plus serial decode, optical motion, calibration, full-map search and independent verification. Preload excluded. No ground truth from the server. No coordinate list or archive poses passed to localization.')
    write(dest,report)
    print(tag,report['count'],report['able'],report['confirmed'],report['timely'])

if __name__=='__main__':
    args=sys.argv[2:]
    run(sys.argv[1],*[float(x)for x in args if x!='--settle'],settle='--settle'in args)
