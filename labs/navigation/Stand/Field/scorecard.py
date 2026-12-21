"""Paired cold-start comparisons and compact error summaries. No position inference here."""
from Field.validation import labels,grade_all,packets
from Field import *
from collections import Counter

SETS=dict(departures=16,survey=72,classic=36,**{'blind-v2':24,'holdout-v3':6},retained=5,unseen=72,far=160,roam=80)
def success(v):
    return v['accepted']and v['distance']<=.5 and v['heading']<=3.
def metrics(rows):
    acc=[q for q in rows if q['accepted']]
    ok=[q for q in rows if success(q)]
    return dict(n=len(rows),right=len(ok),refused=len(rows)-len(acc),wrong=len(acc)-len(ok),
                in5=sum(q['elapsed']<=5 for q in ok),in10=sum(q['elapsed']<=10 for q in ok),
                allSeconds=stats([q['elapsed']for q in rows]),acceptedSeconds=stats([q['elapsed']for q in acc]),
                metres=stats([q['distance']for q in acc]),degrees=stats([q['heading']for q in acc]))
def groups(rows,key):
    out={}
    for name in sorted(set(q[key]for q in rows)):
        part=[q for q in rows if q[key]==name];a=metrics(part)
        out[name]={k:a[k]for k in ('n','right','refused','wrong','in5','in10')}
    return out

def report(version='g5',tags=None):
    out=dict(revision=REV,version=version,maxDistance=.5,maxHeading=3.,
             clock='preloaded map and supplied RGB frames through calibration and decision, render time separate',cases={})
    for tag in tags or SETS:
        fn=RUNS/f'{version}-{tag}.json'
        if not fn.exists():continue
        lab=labels(tag);results=read(fn)
        if tag=='retained':
            from Field.validation import retained
            lab={name:lab[name]for name,_,_ in retained()}
        if len(results)!=SETS[tag]or set(lab)!={r['id']for r in results}:raise ValueError((version,tag,len(results),len(lab)))
        rows=grade_all(tag,results)
        if read(fn.with_name(fn.stem+'-scores.json'))!=rows:raise ValueError('Scorer discrepancy')
        c=out['cases'][tag]=dict(**metrics(rows),evidence=digest(fn),misses=[q['id']for q in rows if not success(q)],
            errors=[q for q in rows if q['accepted']and not success(q)])
        if tag in ('unseen','survey','departures','far','roam'):c.update(weather=groups(rows,'label'))
        if tag in ('unseen','far','roam'):
            roster=RUNS/tag
            if digest(roster/'plan.json')!=read(RESULTS/f'summary-{tag}-plan.json')['plan']:raise ValueError('Plan changed')
            if list(lab)!=[name for name,_ in packets(roster)]:raise ValueError('Invalid capture roster')
            for q in rows:
                name=q['id'];m=read(roster/(name+'.json'))
                if m['source']!=lab[name]or m['digest']!=digest(roster/(name+'.npz')):raise ValueError(name)
                q.update(kind=lab[name]['kind'],group=lab[name]['group'],render=m['seconds'])
            c.update(kind=groups(rows,'kind'),density=groups(rows,'group'),inputs=digest(roster/'inputs.json'),
                     capturePlusSearch=stats([q['elapsed']+q['render']for q in rows]),
                     renderingSeconds=stats([q['render']for q in rows]),rightPlusCaptureIn10=sum(success(q)and q['elapsed']+q['render']<=10. for q in rows))
        print(tag,c['right'],c['refused'],c['wrong'],c['in5'],c['allSeconds']['p50'],flush=True)
    save('blind-'+version,out)
    return out
if __name__=='__main__':report(*sys.argv[1:2])
