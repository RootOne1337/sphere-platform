"""Forward-only verification on real Android frames after an accepted visual opening.

Use the original output pose and optical calibration. Never use a command log,
a tracked game position, route waypoints or a later part of the recording as a seed.
"""
from Field import *
from Field.archive import captures,sample,pair
from Field.sa_client import clip_pose,credible
from Field.sa_structures import stable
from Field.sa_mobile_global import WorldRays
from contextlib import closing
import cv2,re,psutil

def opening(tag,index,path):
    source=RESULTS/f'summary-sa-opening-{tag}.json'
    report=read(source)
    raw=CACHE/f'mobile-opening-{tag}.json'
    if digest(raw)!=report['evidence']:raise ValueError('Different opening trace')
    obs=report['observations'][index]
    if not obs['confirmed']or not obs['timely']or obs['source']!=digest(path):raise ValueError('No verified seed')
    item=next(v for v in read(raw)if v['index']==index)
    proof=item['record']['proof']
    cal=item['calibration']
    final=next(q for q in proof['attempts'] if q.get('agreement'))
    if final['agreement']!=obs['fix']:raise ValueError('Wrong acceptance')
    heading=angle(final['az']+math.radians(cal['angles'][-1]))
    pitch=final['pitch']+cal['pitch'][-1]-float(np.median(cal['pitch']))
    return dict(eye=obs['fix']['cameraXYZ'],az=heading,pitch=pitch,focal=cal['focal'],
                anchor=obs['frames'][-1],time=obs['times'][-1],observed=obs['last'],
                ready=obs['elapsed'],source=obs['source'],opening=digest(source))

def feature(orb,im):
    keys,desc=orb.detectAndCompute(cv2.cvtColor(im,cv2.COLOR_BGR2GRAY),None)
    return np.array([q.pt for q in keys]),desc

def follow(scene,path,seed,duration,*,compass=False,lens=None,guard=False):
    from Field.sa_android_roll import Roll
    latch=Roll() if guard else None
    alternate=None
    from Field.sa_android_compass import Reorientation
    recovery=Reorientation(seed) if compass else None
    orb=cv2.ORB_create(800,scaleFactor=1.21,nlevels=7,edgeThreshold=19,fastThreshold=9)
    matcher=cv2.BFMatcher(cv2.NORM_HAMMING)
    eye=np.array(seed['eye'])
    h,p,f=seed['az'],seed['pitch'],seed['focal']
    prior=None;last=0.;lastFix=seed['time'];rows=[]
    with closing(sample(path,step=1.e-6,limit=24000))as source:
        for i,t,im in source:
            if i<seed['anchor']:continue
            if t>seed['ready']+duration:break
            if prior is not None and t-last<.195:continue
            tic=time.perf_counter()
            now=feature(orb,im)
            if prior is None:
                if i!=seed['anchor'] or abs(t-seed['time'])>.01:raise ValueError('Lost first frame')
                if lens is not None:
                    from Field.sa_android_lens import calibrate
                    lens.update(calibrate(scene,im,seed))
                    f=lens['chosen']
                    if guard and abs(f-seed['focal'])>.01:alternate=seed['focal']
                    if recovery:recovery.focal=f
                prior=now;last=t;continue
            rot=pair(prior,now,matcher,f) if t-last<.8 else None
            blocked=latch.update(p,rot) if latch else False
            if rot is not None:
                dh=cv2.Rodrigues(rot[0])[0].reshape(-1)
                h=angle(h-dh[1]);p=limit(p+dh[0],-.48,.45)
            def try_focal(focal):
                candidate=clip_pose(scene,im,eye,h,p,focal=focal)
                delta=math.dist(eye,candidate['eye'])
                yaw=abs(angle(candidate['az']-h))
                accepted=(credible(candidate) or stable(candidate))and delta<min(1.7,.26+3.8*(t-lastFix))and yaw<.119
                return candidate,delta,yaw,accepted
            switched=False
            if blocked:
                guess,shift,turn,ok={'trace':[]},None,None,False
            else:
                guess,shift,turn,ok=try_focal(f)
                if alternate is not None and not ok and len(guess['trace'])>=3:
                    other=try_focal(alternate)
                    if other[-1]:
                        guess,shift,turn,ok=other
                        f,alternate=alternate,f
                        if recovery:recovery.focal=f
                        switched=True
            relock=None
            if recovery and not ok and not blocked:
                result=recovery.retry(scene,im,t,eye,h,p,lastFix)
                if result:
                    guess,relock=result
                    shift=math.dist(eye,guess['eye'])
                    turn=abs(angle(guess['az']-h))
                    ok=True
            proof=guess['trace'][-1] if guess['trace'] else {}
            roll=scale(math.degrees(latch.angle))if latch else None
            if ok:
                if latch:latch.confirmed()
                eye=np.array(guess['eye']);h=guess['az'];p=guess['pitch'];lastFix=t
            if t>seed['observed']+.001:
                rows.append(dict(frame=i,t=scale(t),public=t>=seed['ready'],optical=rot is not None,relock=relock,
                                 pose=[*eye.tolist(),h,p]if ok else None,drift=scale(shift)if not blocked else None,
                                 yaw=scale(turn)if not blocked else None,roll=roll,blocked=blocked,
                                 switched=switched,focal=scale(f),
                                 checks=len(guess['trace']),ratio=proof.get('ratio'),inliers=proof.get('inliers'),
                                 residual=proof.get('residual'),seconds=scale(time.perf_counter()-tic)))
            prior=now;last=t
    return rows

def analyze(rows,seed):
    after=[r for r in rows if r['public']]
    ok=[q for q in after if q['pose']]
    times=[seed['ready']]+[r['t']for r in ok]+[after[-1]['t']if after else seed['ready']]
    return dict(total=len(after),verified=len(ok),blocked=sum(r['blocked']for r in after),
                switches=sum(r['switched']for r in after),recovered=sum(q.get('relock')is not None for q in ok),rate=scale(len(ok)/max(1,len(after))),
                optical=sum(q['optical']for q in after),seconds=stats([q['seconds']for q in after]),
                largestGap=scale(max(np.diff(times))),last=ok[-1]['t'] if ok else None,
                peakTranslation=scale(max((math.dist(r['pose'][:3],seed['eye'])for r in ok),default=0.)))

def run(label,ids,duration,tag='settle-b',*,compass=False,lens=False,guard=False):
    if not re.fullmatch('[a-z0-9-]+',label)or not 1<=duration<=240:raise ValueError('Invalid trial')
    target=RESULTS/f'summary-sa-android-follow-{label}.json'
    if target.exists():raise FileExistsError(target)
    result=[]
    with closing(WorldRays())as scene:
        for i in ids:
            path=captures()[i];seed=opening(tag,i,path)
            optic={} if lens else None
            rows=follow(scene,path,seed,duration,compass=compass,lens=optic,guard=guard)
            cache=CACHE/f'follow-{label}-{i:02d}.json'
            if cache.exists():raise FileExistsError(cache)
            write(cache,rows)
            info=analyze(rows,seed)
            result.append(dict(index=i,seed=seed,lens=optic,trace=digest(cache),stats=info))
            print('verified',i,info,flush=True)
    write(target,dict(seconds=duration,guard=digest(SOURCE/'sa_android_roll.py') if guard else None,
                      lens=digest(SOURCE/'sa_android_lens.py') if lens else None,
                      compass=digest(SOURCE/'sa_android_compass.py') if compass else None,clips=result,code=digest(SOURCE/'sa_android_trace.py'),
                      permitMotion=False,limits='Offline replay. Reacquire from the same seed only. Unconfirmed positions omitted. Times are per update, excluding video decoding. No movement truth, position or steering derived from the game server.'))

if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    run(sys.argv[1],[int(x)for x in sys.argv[3:]if x not in ('--compass','--lens','--guard')],float(sys.argv[2]),compass='--compass'in sys.argv[3:],lens='--lens'in sys.argv[3:],
        guard='--guard'in sys.argv[3:])
