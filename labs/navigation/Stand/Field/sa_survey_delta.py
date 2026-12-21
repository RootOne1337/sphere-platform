"""Paired image-level score. Count all original acquisition failures as failed starts."""
from Field import *
from collections import Counter


def summarize(phase='visible'):
    rows=[]
    sources={}
    for group in ('range','factor','season'):
        def inputs(base):
            tag=base+'-'+group+'-a'
            grade=RESULTS/f'summary-sa-paired-{tag}.json'
            cases=RESULTS/f'summary-sa-global-{tag}.json'
            provenance=RESULTS/f'summary-registered-{tag}.json'
            report=read(grade)
            if digest(provenance)!=report['registration']:raise ValueError('Different registration')
            data=read(cases)['trials']
            if len(data)!=96 or len(set(q['packet'] for q in data))!=96:raise ValueError('Incomplete series')
            sources[tag]=dict(grade=digest(grade),cases=digest(cases),preparation=report['startup'])
            return {q['id']:q for q in data},set(report['acquisitionFailures'])
        before,old=inputs('single')
        after,bad=inputs(phase)
        if old!=bad or before.keys()!=after.keys():raise ValueError('Different suite')
        for k,r in after.items():
            if before[k]['packet']!=r['packet']:raise ValueError('Different input')
            rows.append(dict(id=k,site=group+'-'+k[-2:],packet=r['packet'],acquired=k not in bad,
                before=bool(k not in old and before[k]['onTime']),after=bool(k not in bad and r['onTime']),
                wrong=bool(k not in bad and r['accepted']and not r['accurate']),
                late=bool(k not in bad and r['accurate']and not r['onTime']),seconds=r['combined'],
                distance=r.get('error'),heading=r.get('degrees')))
    if len(set(q['packet']for q in rows))!=288:raise ValueError('Cross-suite duplicate')
    names=set(q['site']for q in rows)
    def outcomes(k):
        n=Counter(q['site']for q in rows if q[k])
        return dict(onTime=sum(n.values()),always=sum(x==4 for x in n.values()),never=sorted(names-set(n)))
    good=[q for q in rows if q['after']]
    score=dict(before=outcomes('before'),after=outcomes('after'),total=len(rows),sites=len(names),
        lost=[q['id']for q in rows if q['before']and not q['after']],
        gained=[q['id']for q in rows if q['after']and not q['before']],
        issues=[q['id']for q in rows if not q['acquired']],wrong=sum(q['wrong']for q in rows),
        late=sum(q['late']for q in rows),
        **{k:stats([q[k]for q in good])for k in ('seconds','distance','heading')})
    save('sa-survey-'+phase,dict(score=score,sources=sources,rows=rows,
        scope='Original grading failures count in the denominator. The second pass is on identical pixels, not independent places. Sensor warm-up excluded. Offline camera errors only.'))
    print(score,flush=True)


if __name__=='__main__':summarize()
