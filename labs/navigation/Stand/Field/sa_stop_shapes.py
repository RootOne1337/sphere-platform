"""Paired repeat using the same lossless compressed frames from the synchronised benchmark."""
from Field.sa_stop_bench import *
from Field import digest
from Field.sa_road_shapes import confirm as structural
from Field import sa_stop_bench as baseline


def cached(name,rows,offset):
    path=CACHE/f'sync-joint-{name[9:]}.npz'
    if not path.exists():
        return views(name,rows,offset)
    with np.load(path)as obj:
        return [(float(t),cv2.imdecode(obj[f'v{k}'],1))for k,t in enumerate(obj['times'])]


def study_shapes():
    cv2.setNumThreads(1)
    proc=psutil.Process()
    proc.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    proc.cpu_affinity(proc.cpu_affinity()[-3:])
    preload()
    baseline.confirm=structural
    baseline.views=cached
    groups={}
    for tag,names in GROUPS.items():
        before=read(RESULTS/f'summary-sa-stops-{tag}-sync.json')
        sources={}
        for short in names:
            result=measure('delivery-'+short)
            old=before['sources'][short]
            if old['source']!=result['source']:raise ValueError(short)
            for x,y in zip(old['answers'],result['answers'],strict=True):
                if x['at']!=y['at']or x['candidate']!=y['candidate']:raise ValueError('Different sampled stop')
                y.update(baseline=x['state'])
            sources[short]=result
        answers=[a for f in sources.values()for a in f['answers']]
        counts=dict(total=len(answers),before=before['counts']['confirmed'],passed=sum(q.get('ok',False)for q in answers),
                    wrong=sum(q.get('ok')is False for q in answers),denied=sum('ok'not in q for q in answers))
        groups[tag]=dict(counts=counts,sources=sources)
        print('TEST',tag,counts,flush=True)
    save('sa-stops-shapes-wide',dict(groups=groups,method=digest(SOURCE/'sa_road_shapes.py'),
        limits='Known stops from earlier offline rides. Ground truth only after the archived pose hypotheses were tested. A live restart additionally needs another view and a check of the next metres.'))


if __name__=='__main__':study_shapes()
