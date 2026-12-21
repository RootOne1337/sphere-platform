"""Small optional shortlist for operator-supplied places. The fallback covers the entire atlas.
Only stationary map renders are indexed. No camera traces enter the catalogue.
"""
from Field.sa_sweep import *
from Field.stereo import verify_close,partial_scene,refine,agreement,accepted_model
from Field.context import directions,highpass
from Field.rings import Hit,polar
from scipy import fft
import hashlib

WIDTH=512
LEVELS=np.linspace(.282,-.338,16).astype('f')
VERSION='place-v4'
SCHEMA='place-v1'
def fixtures():
    """Seven laboratory positions, not claimed to be real game spawn points."""
    from Field.sa_long import cases
    points=[read(SOURCE_GAME/'sphere-route.json')['start']]
    points.extend(read(RUNS/(name+'.json'))['request'][0]for name,h,w in cases.values())
    return np.array(sorted(points),dtype='f')

def normalize(pixels):
    x=highpass(pixels.astype('f')).astype('f')
    return x/(np.linalg.norm(x)+1.e-6)
def descriptors(starts):
    ray=directions(np.arange(WIDTH)*math.tau/WIDTH,LEVELS).reshape(-1,3)
    steps=np.arange(-2,3,dtype='f')*.7
    delta=np.array([[x,y,1.6]for x in steps for y in steps],dtype='f')
    def signature(eye):
        pixels,depth=scene.sample(np.broadcast_to(eye,ray.shape),ray)
        return normalize(pixels.reshape(len(LEVELS),WIDTH,3))
    jobs=[]
    for group,i in enumerate(starts):
        scene=partial_scene(i)
        eyes=i[None,:]+delta
        jobs.extend((group,e,signature(e))for e in eyes)
        del scene
    return tuple(map(np.stack,zip(*jobs)))

def trusted(last):
    return bool(last and last['accepted']and last['inliers']>=155 and last['views']>=3
        and last['ratio']>=.86 and last['residual']<=.40 and np.linalg.norm(last['shift'][:3])<.045)

class Places:
    def __init__(self,points):
        tic=time.perf_counter()
        points=np.asarray(points,dtype='f')
        if not 0<len(points)<=64 or points.shape!=(len(points),3)or not np.isfinite(points).all():raise ValueError('Bad points')
        key=hashlib.sha256(points.tobytes()+REV.encode()+SCHEMA.encode()).hexdigest()[:20]
        path=CACHE/f'places-{key}.npz'
        if path.resolve()!=path.absolute():raise RuntimeError('Invalid cache')
        self.ready=path.exists()
        if not self.ready:
            group,eyes,desc=descriptors(points)
            with path.with_suffix('.partial').open('xb')as f:
                np.savez(f,group=group,eyes=eyes,desc=desc.astype('f2'),points=points)
            path.with_suffix('.partial').replace(path)
        with np.load(path,allow_pickle=False)as data:
            if not np.array_equal(data['points'],points):raise ValueError('Point cache mismatch')
            self.group=data['group'];self.eyes=data['eyes'];self.ref=fft.rfft(data['desc'].astype('f'),axis=2)
        self.init=scale(time.perf_counter()-tic)
        self.size=path.stat().st_size
        self.places=len(points)
    def shortlist(self,sweep):
        rgb,visible=polar(sweep.images,sweep.angles,sweep.pitch,WIDTH,LEVELS)
        if visible.mean()<.985:return []
        template=fft.rfft(normalize(rgb),axis=1).conj()
        values=fft.irfft((self.ref*template[None]).sum(axis=1),axis=1)
        idx=values.argmax(1);score=values[np.arange(len(values)),idx]
        output=[]
        for i in np.argsort(-score):
            if any(self.group[p.index]==self.group[i]for p in output):continue
            output.append(Hit(int(i),self.eyes[i].tolist(),angle(idx[i]*math.tau/WIDTH),scale(score[i])))
        return output
    def locate(self,sweep):
        tic=time.perf_counter()
        pool=self.shortlist(sweep)
        ranks=scale(time.perf_counter()-tic)
        attempts=[];pose=None;scene=None
        if pool and pool[0].score>=.155 and (len(pool)==1 or pool[0].score-pool[1].score>=.045):
            hit=pool[0]
            before=time.perf_counter()
            scene=partial_scene(hit.eye)
            load=scale(time.perf_counter()-before)
            if hasattr(sweep,'original'):
                from Field.sa_optics import optimize
                result=optimize(scene,hit,sweep)
            else:result=refine(scene,hit,sweep.images,sweep.angles,sweep.pitch,maxiter=4)
            last=result['checks'][-1]
            area=agreement(scene,result,sweep)if trusted(last)else {}
            ok=bool(result['accepted']and trusted(last)and accepted_model(result,area))
            attempts.append(dict(kind='places',test=result,context=area,accept=ok,load=load,
                                 initial=dict(eye=hit.eye,score=hit.score,heading=hit.heading)))
            if ok:pose={k:result[k]for k in ('eye','heading','pitch')}
            else:scene=None
        return pose,scene,dict(accepted=bool(pose),fix=pose,attempts=attempts,rank=ranks,
                elapsed=scale(time.perf_counter()-tic),votes=[h.score for h in pool[:3]],catalogue=self.places)

def absent(series='places-negative-v4'):
    """For each recording, exclude the right anchor and verify that no alternate address is issued."""
    from Field.sa_benchmark import FIRST
    import copy
    from Field.sa_long import cases
    bank=Places(fixtures())
    targets={'yard':read(SOURCE_GAME/'sphere-route.json')['start']}
    targets.update({k:read(RUNS/(v[0]+'.json'))['request'][0]for k,v in cases.items()})
    report=[]
    for name in FIRST:
        i=np.argmin(np.linalg.norm(fixtures()-targets[name],axis=1))
        p=copy.copy(bank);m=bank.group!=i
        p.group=p.group[m];p.ref=p.ref[m];p.eyes=p.eyes[m];p.places-=1
        sweep,_=prepare(*packet(name))
        response=p.locate(sweep)[2]
        item=dict(id=name,accepted=response['accepted'],elapsed=response['elapsed'],votes=response['votes'],checked=len(response['attempts']))
        report.append(item)
    save('sa-'+series,dict(defined='Six locations, correct anchor held out of each of the seven tests',results=report,errors=sum(x['accepted']for x in report)))

if __name__=='__main__':
    from Field.sa_benchmark import FIRST,replay,summarize
    bank=Places(fixtures())
    print('places',bank.places,bank.init,bank.size,flush=True)
    for name in FIRST:
        if not (NATIVE/f'{name}-{VERSION}.json').exists():replay(bank,lambda bank,sweep,budget:bank.locate(sweep),name,VERSION)
        r=read(NATIVE/f'{name}-{VERSION}.json')['response']
        print(name,r['votes'],flush=True)
    summarize(VERSION)
    if not (RESULTS/'summary-sa-places-negative-v4.json').exists():absent()
