"""Count and grade different types of image feedback after a scooter run."""
from Field.sa_session import NATIVE
from Field.sa_bike import evaluate
from Field import *
import re

def inspect(name):
    if not re.fullmatch('delivery-[a-z]+',name):raise ValueError(name)
    src=NATIVE/f'{name}.json'
    graded=read(RESULTS/f'summary-sa-{name}.json')
    if digest(src)!=graded['trace']:raise ValueError('Different trip')
    data=read(src)
    motion=[p for p in data['skeleton']if p[0]>=0.]
    rows=data['rows']
    def confirmed(q):
        return q['accepted']and motion[0][0]<=q['t']<=motion[-1][0]
    all_frames=evaluate(rows,motion)
    if all_frames!=graded['bike']['vision']:raise ValueError('Reference score changed')
    methods={'strip':[],'features':[],'other':[]}
    for r in rows:
        kind='strip'if r.get('strip')else 'features'if r.get('inliers')else 'other'
        methods[kind].append(r)
    scores={k:evaluate(g,motion)for k,g in methods.items()if sum(confirmed(q)for q in g)>1}
    if sum(u['valid']for u in scores.values())!=all_frames['valid']:raise ValueError('Unattributed feedback')
    spans=[];start=None;final=None
    for v in rows:
        if v['accepted']:continue
        if start is None or v['fail']==1:
            if start is not None:spans.append([start,final])
            start=v['t']
        final=v['t']
    if start is not None:spans.append([start,final])
    per=[u['strip']for u in methods['strip']if u['accepted']]
    result=dict(name=name,trace=graded['trace'],overall=all_frames,tracks=scores,misses=len(spans),
        spanSeconds=stats([b-a for a,b in spans])if spans else None,
        margin=stats([min(x['margin'])for x in per])if per else None,
        limits='Observer grades accepted camera states after the run. Strip uses separate left and right tests. Individual method gaps include time on the other tracker. Refusal spans exclude brake and restart latency.')
    save('sa-feedback-'+name,result)
    print(name,len(spans),[(k,t['valid'],t['error']['p95'],t['error']['max'])for k,t in scores.items()])
    return result

if __name__=='__main__':
    for name in sys.argv[1:]:inspect(name)
