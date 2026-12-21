"""Paired bearing recovery and wrong-place controls on genuine Android frames."""
from Field.sa_android_trace import *
from Field.sa_android_compass import Reorientation

def challenge(scene,seed,im):
    initial=np.asarray(seed['eye'])
    origin=seed['az']
    stale=angle(origin+1.57)
    result=Reorientation(seed).retry(scene,im,1.,initial,stale,seed['pitch'],0.)
    if result is None:return
    pose,note=result
    return dict(shift=scale(math.dist(pose['eye'],initial)),turn=scale(math.degrees(angle(pose['az']-origin))),**note)

def run(name):
    if not re.fullmatch('[a-z0-9-]+',name):raise ValueError(name)
    target=RESULTS/f'summary-sa-compass-challenge-{name}.json'
    if target.exists():raise FileExistsError(target)
    pool=[];rows=[]
    for q in read(RESULTS/'summary-sa-android-follow-initial.json')['clips']:
        i=q['index']
        path=captures()[i]
        seed=opening('settle-b',i,path)
        with closing(sample(path,step=1.e-6,limit=2200))as frames:
            im=next(im for k,t,im in frames if k==seed['anchor'])
        pool.append((i,seed,im))
    with closing(WorldRays())as scene:
        for i,seed,im in pool:
            positive=challenge(scene,seed,im)
            controls=[]
            for j,other,wrong in pool:
                if math.dist(seed['eye'],other['eye'])>50.:
                    controls.append(dict(source=j,hit=challenge(scene,seed,wrong)))
            for d in (4.,13.):
                for v in ([d,0.,0.],[-d,0.,0.],[0.,d,0.],[0.,-d,0.]):
                    shifted=dict(seed,eye=(np.asarray(seed['eye'])+v).tolist())
                    controls.append(dict(offset=v,hit=challenge(scene,shifted,im)))
            rows.append(dict(index=i,positive=positive,controls=controls))
            print(i,positive is not None,len(controls),sum(bool(q['hit'])for q in controls),flush=True)
    total=sum(len(r['controls'])for r in rows)
    failed=sum(bool(q['hit'])for r in rows for q in r['controls'])
    passed=sum(bool(r['positive'] and abs(r['positive']['turn'])<2 and r['positive']['shift']<.2) for r in rows)
    write(target,dict(positive=passed,negatives=total,acceptedWrong=failed,cases=rows,
          mechanism=digest(SOURCE/'sa_android_compass.py'),source=digest(RESULTS/'summary-sa-android-follow-initial.json'),
          limits='No independent ground truth. The positive frame participated in the opening. Controls use the same camera at deliberately shifted locations and unrelated real frames. No steering.'))
    print('compass',passed,total,failed)

if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    run(sys.argv[1])
