"""Diagnostic Android gate ablations. These are not new test locations.

Start with an earlier global candidate. Substitute a nearby location, a wrong
direction, unrelated real frames, or replace only withheld bearings.
"""
from Field.sa_opening import *
from Field.sa_arc_proof import validate
from copy import deepcopy
from collections import Counter

def cases(tag):
    src=CACHE/f'mobile-opening-{tag}.json'
    info=read(RESULTS/f'summary-sa-opening-{tag}.json')
    if digest(src)!=info['evidence']:raise ValueError('Different source decisions')
    for r in read(src):
        index=r['index']
        settle=info.get('settle',False)
        with frames_for(captures()[index],info['step'],settle)as frames:
            sw,cal,obs=capture(frames,info['latest'],info['target'],settle=settle)
        if not sw or obs['frames']!=info['observations'][index]['frames']:raise ValueError('Capture changed')
        pred=next((x for x in r['record']['proof']['attempts']if x.get('probes')),None)
        if pred:
            yield index,sw,{k:pred[k]for k in ('eye','az','pitch','fit','checks')}

def altered(seed,sw,other):
    yield 'unmodified',sw.client,deepcopy(seed)
    for dx,dy in [(0.,.85),(.85,0.),(-.85,0.),(0.,-.85),(-3.8,0.),(0.,3.8)]:
        v=deepcopy(seed)
        v['eye']=(np.array(v['eye'])+[dx,dy,0.]).tolist()
        yield 'near'if abs(dx+dy)<1. else 'street',sw.client,v
    for degree in (5.,-5.,25.):
        v=deepcopy(seed)
        v['az']=angle(v['az']+math.radians(degree))
        yield 'rotated',sw.client,v
    yield 'identical',sw.client[:1]*len(sw.client),deepcopy(seed)
    yield 'mixed',[other.client[j%len(other.client)]for j in range(len(sw.client))],deepcopy(seed)
    held=[min(abs(angle(y-sw.angles[j])) for j in seed['fit'])>=math.radians(11.)for y in sw.angles]
    yield 'unrelated holdout',[other.client[j%len(other.client)]if flag else sw.client[j]for j,flag in enumerate(held)],deepcopy(seed)

def check(tag,version):
    import psutil
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    if not all(re.fullmatch('[a-z0-9-]+',v)for v in [tag,version]):raise ValueError('Tag')
    dest=RESULTS/f'summary-sa-structure-{version}.json'
    if dest.exists():raise FileExistsError(dest)
    source=list(cases(tag))
    results=[];total=Counter();errors=[]
    for j,(index,sw,seed)in enumerate(source):
        other=next(q for _,q,p in source if xy(seed['eye'],p['eye'])>500.)
        a=seed['eye']
        item=dict(index=index)
        with closing(WorldRays((a[0]-155,a[0]+155,a[1]-155,a[1]+155),threads=2))as scene:
            for mode,raw,pose in altered(seed,sw,other):
                temp=sw.client
                sw.client=raw
                try:value=validate(scene,sw,raw,pose)
                finally:sw.client=temp
                if mode=='unmodified':
                    item.update(confirmed=bool(value),fix=value,objects=pose.get('structures'),
                        frames=[r['frame']for r in pose.get('probes',[])if r['stable']])
                else:
                    total[mode]+=1
                    if value:errors.append(dict(index=index,mode=mode,fix=value))
        results.append(item)
        print('record',index,item['frames'],item.get('fix'),len(errors),flush=True)
    write(dest,dict(tag=tag,version=version,accepted=sum(r['confirmed']for r in results),cases=results,controls=dict(total),
        failed=errors,permitMotion=False,scope='Development replay of previous proposals on Android. No independent server position. Negative controls deliberately retain favourable central fits. Local world cutouts are used to keep the benchmark small.'))
    if errors:raise ValueError('Accepted a falsified pose or observation')
if __name__=='__main__':check(sys.argv[1],sys.argv[2])
