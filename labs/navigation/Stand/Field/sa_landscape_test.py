"""Replay previous proposals and deliberately wrong alignments. Never infer speed or coverage from this set."""
from types import SimpleNamespace
from Field.sa_contour_replay import *
from Field.sa_contour import inspect
from Field.sa_metre_pose import AllWeather
from Field.sa_verge import observe,supported
from Field.sa_fast import prove,separated,longitudinal,repeat_check
from Field.sa_twins import twins


def check(scene,sw,out):
    initial=out['initial']
    row=np.array([*initial['eye'],initial['heading'],initial['score'],0.])
    q=prove(scene,sw,row)
    separated(scene,sw,q)
    longitudinal(scene,sw,q)
    repeat_check(scene,sw,q)
    bank=SimpleNamespace(scene=scene,metre=SimpleNamespace(sky=True))
    AllWeather.evidence(bank,sw,q)
    z=q['test']['checks'][-1]
    if not(z and z['ratio']>=.86 and z['residual']<=.40):q.update(accept=False)
    return q


def controls(scene,sw,pose):
    rows=[]
    for step in (.65,2.4,4.65,8.63):
        for turn in (0.,math.pi/2,math.pi,3*math.pi/2):
            h=pose['heading']+turn
            eye=np.array(pose['eye'])+step*np.array([math.cos(h),math.sin(h),0.])
            proof=observe(scene,sw,dict(pose,eye=eye))
            rows.append(dict(step=step,bearing=scale(turn),passVerge=supported(proof),points=proof.get('all',{}).get('agree',0)))
    for turn in (.12,-.12,math.pi/2,math.pi):
        v=observe(scene,sw,dict(pose,heading=pose['heading']+turn))
        rows.append(dict(step=0.,bearing=scale(turn),passVerge=supported(v),points=v.get('all',{}).get('agree',0)))
    return rows


def replay(tag,version):
    data=[]
    with closing(SplitRays(threads=3))as scene:
        twins();volumes()
        for row in read(RESULTS/f'summary-sa-global-{version}.json')['trials']:
            name=row['id']
            d=read(NATIVE/f'{name}-{version}.json')['response']
            options=[q for q in d['attempts'] if (q['test']['checks'][-1]or{}).get('ratio',0)>.69]
            if not options:continue
            sw,_=raw_sweep(*packet(name),1)
            start=time.perf_counter()
            for initial in options:
                answer=check(scene,sw,initial)
                if answer['accept']:break
            elapsed=scale(time.perf_counter()-start)
            o=answer['test']
            poses=controls(scene,sw,o)
            tr=next(x for x in read(NATIVE/f'{name}-truth.json')['skeleton']if x[0]>=0)
            err=scale(xy(o['eye'],tr[13:16]))
            deg=scale(abs(math.degrees(angle(o['heading']-math.atan2(tr[17],tr[16])))))
            row=dict(id=name,source=d['accepted'],accepted=answer['accept'],time=elapsed,xy=err,degrees=deg,
                     method=answer.get('distinct'),verge=answer.get('verge'),twins=answer.get('twins'),
                     occluding=answer.get('occluding'),controls=poses)
            data.append(row)
            print(name,row['accepted'],err,elapsed,row['method'],sum(v['passVerge']for v in poses),flush=True)
        for old in read(RESULTS/'summary-sa-twins-districts-v1.json')['cases']:
            if not old.get('proofs'):continue
            name=old['id'];version0=old['version']
            d=read(NATIVE/f'{name}-{version0}.json')['response']
            sw,_=raw_sweep(*packet(name),1)
            q=d['attempts'][-1]
            challenge(scene,sw,q)
            t=next(x for x in read(NATIVE/f'{name}-truth.json')['skeleton']if x[0]>=0)
            o=q['test']
            data.append(dict(id=name,source=True,accepted=q['accept'],twins=q.get('twins'),controls=[],
              xy=scale(xy(t[13:16],o['eye'])),degrees=scale(abs(math.degrees(angle(o['heading']-math.atan2(t[17],t[16])))))))
    total=sum(len(r['controls'])for r in data)
    false=sum(v['passVerge']for r in data for v in r['controls'])
    wrong=sum(r['accepted']and(r['xy']>.50 or r['degrees']>3.)for r in data)
    save('sa-landscape-'+tag,dict(controls=total,false=false,wrong=wrong,cases=data,
       scope='Only previous high-scoring proposals. Controls test the fixed verge gate alone. No timing or generalisation claim.'))
    print('total',len(data),'accepted',sum(r['accepted']for r in data),'wrong',wrong,'controls',total,false,flush=True)
    if false or wrong:raise AssertionError('Check visual aliases before launch')

if __name__=='__main__':
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    replay(*sys.argv[1:])
