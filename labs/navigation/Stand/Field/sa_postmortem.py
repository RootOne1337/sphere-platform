"""Separate acquisition, retrieval, model fit and final rejection only after all decisions are sealed."""
from Field.sa_session import NATIVE
from Field.sa_regions import CONFIG
from Field import *
import re

def diagnose(run):
    if not re.fullmatch('[a-z0-9-]+',run):raise ValueError(run)
    grade=read(RESULTS/f'summary-sa-global-{run}.json')
    aggregate=read(RESULTS/f'summary-sa-survey-{run}.json')
    if aggregate['seal']!=digest(RESULTS/f'summary-registered-{run}.json'):raise ValueError('Missing source manifest')
    if not len(grade['trials'])==aggregate['total']==24:raise ValueError('Incomplete run')
    results=[]
    registered=read(RESULTS/f'summary-registered-{run}.json')
    options=[]
    for packets in RESULTS.glob('summary-sa-districts-*-packets.json'):
        if digest(packets)!=registered['packets']:continue
        config=packets.with_name(packets.name.replace('-packets.json','.json'))
        if digest(config)!=read(packets)['plan']:raise ValueError('Different site plan')
        options.append(config)
    if len(options)!=1:raise ValueError('Missing survey association')
    for spec,m in zip(read(options[0])['plan'],grade['trials']):
        key=m['id']
        if key!=spec['id']:raise ValueError('Order changed')
        decision=NATIVE/f'{key}-{run}.json'
        evidence=read(decision)
        truth=read(NATIVE/f'{key}-truth.json')
        if digest(NATIVE/f'{key}-ring.npz')!=truth['source']:raise ValueError('Camera changed')
        track=np.array([p for p in truth['skeleton']if 0<=p[0]<=truth['seconds']])
        start=track[0,13:16]
        result=evidence['response']
        tested=[v['test']for v in result['attempts']]
        queued=[h for cluster in result.get('ordered',[])for h in cluster['items']]
        if not queued and 'stages'in result:queued=[r['initial']for r in result['attempts']if 'initial'in r]
        def nearest(seq):return min((scale(xy(start,q['eye']))for q in seq),default=None)
        before=nearest(queued);after=nearest(tested)
        if m['onTime']:reason='success'
        elif m['accurate']:reason='slow'
        elif m['accepted']:reason='false'
        elif not tested and not queued:reason='acquisition' if evidence['preparation'].get('exception')else 'no_test'
        elif after is not None and after<.25:reason='verification'
        elif before is None or before>=10:reason='shortlist'
        elif after is None or after>=10:reason='order'
        else:reason='fit'
        results.append(dict(id=key,group=spec['density'],light=spec['light'],case=reason,elapsed=m['combined'],
             firstCapture=key not in aggregate['acquisitionFailures'],query=digest(decision),input=truth['source'],
             driftZ=scale(np.ptp(track[:,15])),driftXY=scale(np.linalg.norm(track[:,13:15]-start[:2],axis=1).max()),
             nearestInspected=before,nearestAttempt=after,attempts=len(tested),ranking=result.get('rank'),validation=result.get('check')))
    counts={c:sum(r['case']==c for r in results)for c in sorted(set(r['case']for r in results))}
    report=dict(counts=counts,run=run,rows=results,scope='Diagnostics after scoring. Distance to the nearest inspected candidate, not full proposal recall. Drift is measured by the offline observer. Do not feed this file to localization.')
    dest=RESULTS/f'summary-diagnosis-{run}.json'
    if dest.exists()and read(dest)!=report:raise ValueError('Recorded diagnosis changed')
    if not dest.exists():write(dest,report)
    print(counts,'motion >0.10 m',[(x['id'],x['driftZ'])for x in results if x['driftZ']>.10 or x['driftXY']>.10])
if __name__=='__main__':diagnose(sys.argv[1])
