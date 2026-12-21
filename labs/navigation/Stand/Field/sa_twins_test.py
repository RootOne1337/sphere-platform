"""Audit already graded cases. No timing or generalisation claim for this replay."""
from Field.sa_twins import twins,challenge
from Field.sa_campaign import packet,raw_sweep
from Field.sa_focus import WorldRays,closing
from Field.sa_session import NATIVE
from Field import *
from collections import Counter

def evaluate(scene,name,version,row):
    path=NATIVE/f'{name}-{version}.json'
    if digest(path)!=row['decision']or digest(NATIVE/f'{name}-ring.npz')!=row['packet']:raise ValueError('Different source')
    answer=read(path)['response']
    if not answer['accepted']or not row['accepted']:raise ValueError('No initial acceptance')
    out=answer['attempts'][-1]
    t=out['test']
    peers=twins().infer(t['eye'],t['heading'])
    if peers:
        sw,_=raw_sweep(*packet(name),1)
        challenge(scene,sw,out)
    result=out.get('twins',{})
    pos=out['test']
    true=next(q for q in read(NATIVE/f'{name}-truth.json')['skeleton']if q[0]>=0)
    error=xy(pos['eye'],true[13:16])
    yaw=abs(angle(pos['heading']-math.atan2(true[17],true[16])))
    info=dict(id=name,version=version,accepted=out['accept'],accurate=out['accept']and error<=2. and math.degrees(yaw)<=5.,
        before=row['error'],after=scale(error)if out['accept']else None,reason=result.get('reason'),peers=len(peers),
        seconds=result.get('seconds'),combinedEstimate=scale(row['combined']+result.get('seconds',0.)))
    if result.get('proofs'):info['proofs']=result['proofs']
    if result.get('correction'):info['correction']=result['correction']
    return info

def run(tag,versions=('mt-pair-1','mt-dev-a','native-c','all-a')):
    output=RESULTS/f'summary-sa-twins-{tag}.json'
    if output.exists():raise FileExistsError(output)
    cases=[];seen=set()
    with closing(WorldRays())as world:
        twins()
        for version in versions:
            for row in read(RESULTS/f'summary-sa-global-{version}.json')['trials']:
                n=row['id']
                if not row['accepted']or n in seen:continue
                seen.add(n)
                info=evaluate(world,n,version,row)
                cases.append(info)
                if info['peers']:print(n,info['peers'],info['reason'],info['before'],info['after'],info['seconds'],flush=True)
    stats=dict(total=len(cases),applicable=sum(r['peers']>0 for r in cases),
          corrected=sum('correction'in r and r['accurate']for r in cases),
          declined=sum(not r['accepted']for r in cases),wrong=sum(r['accepted']and not r['accurate']for r in cases))
    print(stats)
    write(output,dict(code=digest(SOURCE/'sa_twins.py'),stats=stats,cases=cases,limits='Already scored development observations. Total estimate sums two runs, not an end-to-end time.'))
if __name__=='__main__':run(sys.argv[1])
