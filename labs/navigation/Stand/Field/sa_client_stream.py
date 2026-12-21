"""Online-order archive reader. Stop at the first adequate sweep or at the capture deadline.
No frame names, timings, estimated motion or archive IDs are passed to the map matcher.
"""
from Field.sa_client import *
from Field.archive import pair,sample

def first_turn(frames,budget=8.5):
    alg=cv2.ORB_create(750,scaleFactor=1.21,nlevels=7,edgeThreshold=19,fastThreshold=9)
    matcher=cv2.BFMatcher(cv2.NORM_HAMMING)
    arc=[];prev=None;then=-1.;yaw=0.;peak=0.;checked=0;segments=0
    busy=0.;done=0.;marks=[]
    for j,t,im in frames:
        if t>budget:break
        start=time.perf_counter();checked+=1
        g=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        points,desc=alg.detectAndCompute(g,None)
        current=(np.array([pt.pt for pt in points]),desc)
        motion=pair(prev,current,matcher,201.)if prev is not None and t-then<1 else None
        if motion is None:
            arc=[];segments+=1;yaw=0.
        else:yaw-=math.degrees(cv2.Rodrigues(motion[0])[0].ravel()[1])
        prev=current;then=t
        if not arc or min(abs(yaw-p[0])for p in arc)>=12:
            arc.append((yaw,t,im))
        elif abs(yaw-arc[-1][0])<2:
            arc[-1]=(yaw,t,im)
        arc=[v for v in arc if t-v[1]<=6.][-9:]
        span=max(p[0]for p in arc)-min(p[0]for p in arc)
        peak=max(peak,span)
        elapsed=time.perf_counter()-start;busy+=elapsed;done=max(t,done)+elapsed
        if span>=62 and len(arc)>=4:
            marks=arc
            break
    return [p[2]for p in marks],dict(scanned=checked,lastImage=scale(then),end=scale(done),
                seconds=scale(busy),segments=segments,span=scale(peak),chosen=[scale(p[1])for p in marks])

def test(version,budget):
    if not version.isalnum():raise ValueError(version)
    dest='sa-onset-'+version
    raw=RUNS/(dest+'-observations.json')
    if raw.exists():raise FileExistsError(raw)
    bank=Register();records=[];detail=[]
    for i,src in enumerate(captures()):
        report=read(RUNS/f'archive-{i:02d}.json')
        if digest(src)!=report['sha256']:raise ValueError('Different input')
        started=time.perf_counter()
        frames,meta=first_turn(sample(src),budget)
        cpu=scale(time.perf_counter()-started)
        trial=dict(id=report['id'],sha256=report['sha256'],arc=meta,readerWall=cpu,accepted=False,inTime=False)
        if frames:
            result,diag=decide(bank,frames)
            total=scale(meta['end']+result['seconds'])
            trial.update(decision=result,combined=total,accepted=bool(result['fix']),inTime=bool(result['fix']and total<=10.))
            detail.append(dict(id=trial['id'],**diag))
        print(trial['id'],len(frames),meta['span'],trial['accepted'],trial.get('combined'),
          trial.get('decision',{}).get('group'),trial.get('decision',{}).get('valid'),flush=True)
        records.append(trial)
    write(raw,detail)
    save(dest,dict(limit=budget,inputs=len(records),qualified=len(detail),accepted=sum(r['accepted']for r in records),
      before10=sum(r['inTime']for r in records),trials=records,diagnostic=digest(raw),code=digest(Path(__file__)),
      scope='First turn in each complete Android recording without manual window selection. Warm sites from three rounded estimates plus seven course starts. Timestamps model live arrival, include online selection, exclude offline decode/hash and initial setup. No authoritative coordinates. No control output.'))
if __name__=='__main__':test(sys.argv[1],float(sys.argv[2]))
