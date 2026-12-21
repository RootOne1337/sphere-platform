"""Only after a decision has been scored. Keep retrieval and verification separate."""
import psutil
from Field.sa_global import *
from Field.sa_landmarks import evidence
from Field.sa_relief import inspect,verify,steady
from Field.sa_twins import challenge
from Field.sa_geometry import level
from Field.sa_separation import clear_body

def run(tag='fast-dev-c'):
    result=read(RESULTS/f'summary-sa-global-{tag}.json')
    direct=[];shifted=[]
    with closing(WorldRays(threads=3))as scene:
        for record in result['trials']:
            name=record['id']
            if not name.startswith('pair-'):raise ValueError('Only for development packets')
            source=read(NATIVE/f'{name}-{tag}.json')['response']
            good=[t for t in source['attempts']if t.get('hold')and t.get('objects')]
            if not good:continue
            sw,_=raw_sweep(*packet(name),1)
            truth=next(t for t in read(NATIVE/f'{name}-truth.json')['skeleton']if t[0]>=0)
            for i,t in enumerate(good):
                if not clear_body(t)or t['accept']:continue
                tic=time.perf_counter()
                verify(scene,sw,t)
                if t['accept']:challenge(scene,sw,t)
                elapsed=scale(time.perf_counter()-tic)
                p=t['test']
                dx=xy(p['eye'],truth[13:16])
                deg=math.degrees(abs(angle(p['heading']-math.atan2(truth[17],truth[16]))))
                z=dict(name=name,attempt=i,previouslyCorrect=record['accurate'],passed=t['accept'],xy=scale(dx),angle=scale(deg),
                    seconds=elapsed,proof=t.get('terrain'),control=t.get('translations'))
                direct.append(z)
                print(name,i,z['passed'],z['xy'],z['angle'],elapsed,flush=True)
                if not t['accept']:continue
                assert dx<.5 and deg<3.
                for radius in (.85,2.4,7.07):
                    for az in (p['heading'],p['heading']+math.pi*.5):
                        side=np.array([math.cos(az),math.sin(az),0.])
                        alt=dict(p,eye=np.array(p['eye'])+radius*side)
                        # No re-fitting to the truth. A geometrically bad proposal must
                        # stop even if distant edges are nearly insensitive to this offset.
                        h=independent_test(scene,sw,alt)
                        stable=steady(h.get('check'))if h else False
                        obs=inspect(scene,sw,alt)
                        entry=dict(name=name,radius=radius,stable=stable,margin=obs.get('all',{}).get('margin'))
                        if stable:
                            bad=dict(test=alt,objects=evidence(scene,sw,alt),hold=h,accept=False,context=t['context'])
                            if clear_body(bad):verify(scene,sw,bad)
                            if bad['accept']:challenge(scene,sw,bad)
                            assert not bad['accept'],entry
                        shifted.append(entry)
                break
    report=dict(method=digest(SOURCE/'sa_relief.py'),origin=digest(RESULTS/f'summary-sa-global-{tag}.json'),
        calibration=True,trials=direct,shifted=shifted,passed=sum(d['passed']for d in direct),
        limits='Replay of candidates available in prior responses. Adds no retrieval or runtime claims.')
    report['new']=sum(d['passed']and not d['previouslyCorrect']for d in direct)
    print('PASS',report['new'],'additional cases,',len(shifted),'displaced controls')
    return report

if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    save('sa-relief-recheck',run())
