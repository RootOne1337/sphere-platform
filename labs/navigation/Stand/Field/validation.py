"""Replayable blind evaluations on the questionnaire, simulator and preserved client sweeps."""
from Field.finder import *
from Field.context import archived_sweep
from Field.util_inputs import BATCH,packets
def data(tag):
    if tag=='departures':yield from packets()
    elif tag in ('unseen','far','roam'):yield from packets(RUNS/tag)
    elif tag=='survey':yield from packets(CAPTURE)
    elif tag=='retained':
        for name,images,_ in retained():yield name,images
    elif tag=='real':
        for p in sorted(RUNS.glob('bundle-*.json')):
            d=read(p)
            if 'attempt'in d:yield p.stem,archived_sweep(d)
    else:
        root=WORLD if tag=='classic'else WORLD/tag
        for q in read(root/'queries.json'):
            yield q['id'],read_frames([root/p['path']for p in q['frames']])
def labels(tag):
    if tag=='departures':cases=read(BATCH/'truth.json')
    elif tag in ('unseen','far','roam'):cases=read(RUNS/tag/'plan.json')['cases']
    elif tag=='survey':cases=read(CAPTURE/'truth.json')
    elif tag=='retained':cases=read(RESULTS/'summary-evidence.json')['captures']
    else:
        root=WORLD if tag=='classic'else WORLD/tag
        cases=[dict(**v,pos=v['eye'],label=v['weather'])for v in read(root/'truth.json')['cases']]
    return {v['id']:v for v in cases}
def grade_all(tag,results):
    truth=labels(tag);score=[]
    for result in results:
        q=truth[result['id']];r=result['record']
        t=dict(id=q['id'],label=q.get('label',q.get('mode')),accepted=r['accepted'],elapsed=r['total'])
        if 'error'in r:t.update(rejection=r['error'])
        if r['accepted']:
            pose=r['fix']
            t.update(distance=scale(math.dist(pose['eye'],q['pos'])),heading=scale(abs(math.degrees(angle(pose['heading']-q['yaw'])))))
        if 'attempts'in r:
            t['attempts']=len(r['attempts'])
            t['nearest']=scale(min(math.dist(v['initial']['eye'],q['pos'])for v in r['attempts']))
        score.append(t)
    return score
def calibrate(batch,tag):
    if isinstance(batch,Sweep):return batch
    if tag in ('classic','blind-v2','holdout-v3'):
        # Four archival views use increasing yaw, opposite to the stand motor.
        try:return observe(batch)
        except ValueError:
            # Adjacent views in that rig have only 25 degrees of overlap.
            # Keep the connectivity, residual and match-count gates in adjust().
            frames,az,pitch=canonical(batch,*adjust(batch,np.arange(4)*math.pi/2,pair_limit=94)[:3])
            return observe(frames,calibrated=(az,pitch))
    return basis(batch)

def run(bank,tag,version='g2',ids=None,search=locate_sweep):
    records=[]
    for name,batch in data(tag):
        if ids and name not in ids:continue
        origin=time.perf_counter()
        try:
            sweep=calibrate(batch,tag)
            calibrated=time.perf_counter()
            estimate,scene,record=search(bank,sweep,budget=8.-(calibrated-origin))
            del scene
        except ValueError as ex:record=dict(accepted=False,error=str(ex))
        record.update(total=scale(time.perf_counter()-origin))
        print(tag,name,record['accepted'],len(record.get('attempts',[])),record['total'],flush=True)
        records.append(dict(id=name,record=record))
        write(RUNS/(version+'-'+tag+'.json'),records)
    if tag=='real':return
    rows=grade_all(tag,records)
    write(RUNS/(version+'-'+tag+'-scores.json'),rows)
    print(tag,'accepted',sum(q['accepted']for q in rows),'wrong',[(q['id'],q['distance']) for q in rows if q['accepted']and(q['distance']>.5 or q['heading']>3.)],'time',stats([q['elapsed']for q in rows]),flush=True)
if __name__=='__main__':
    b=Spectrum()
    for tag in sys.argv[1:]or ['real','survey','classic','blind-v2','holdout-v3','retained']:run(b,tag)
