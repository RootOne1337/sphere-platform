"""One registered native packet batch. Search reads pixels and relative capture times only."""
from Field.sa_hybrid import global_hybrid
from Field.sa_campaign import decide_case,summarize
from Field.sa_regions import TAG,CONFIG
from Field.sa_store import Live
from Field import *
from Field.sa_session import NATIVE
from datetime import datetime,timezone
import json,re

def evaluate(name,method=global_hybrid,bank_class=Live,config=CONFIG):
    if not re.fullmatch('[a-z0-9-]+',name):raise ValueError(name)
    group_id=read(config)['tag']
    if not re.fullmatch('sa-districts-[0-9]+',group_id):raise ValueError(group_id)
    source=RESULTS/f'summary-{group_id}-packets.json'
    shots=read(source)
    if shots['plan']!=digest(config)or len(shots['packets'])!=24:raise ValueError('Incomplete survey')
    files=[f.name for f in SOURCE.glob('*.py') if f.name not in ('board.py','board_test.py','sa_panel.py')]
    fingerprint=dict(packets=digest(source),map=REV,run=name,
                     files={f:digest(SOURCE/f)for f in sorted(files)},bank=bank_class.__name__,algorithm=method.__name__)
    seal=RESULTS/f'summary-registered-{name}.json'
    if seal.exists():
        if fingerprint!=read(seal):raise ValueError('Recorded sources changed')
    else:
        if any((NATIVE/(q['id']+'-'+name+'.json')).exists()for q in shots['packets']):raise ValueError('Decisions already exist')
        write(seal,fingerprint)
    names=[s['id']for s in shots['packets']]
    before=time.perf_counter();bank=bank_class();startup=scale(time.perf_counter()-before)
    for spec in shots['packets']:
        key=spec['id']
        if digest(NATIVE/(key+'-ring.npz'))!=spec['sha256']:raise ValueError('Different camera packet')
        if (NATIVE/f'{key}-{name}.json').exists():continue
        decide_case(bank,key,name,method)
    if hasattr(bank,'close'):bank.close()
    if any(digest(SOURCE/f)!=a for f,a in fingerprint['files'].items()):raise RuntimeError('Code changed')
    # The first use of a starting location or an independent body trace is below this point.
    result=summarize(name,names)
    failures={q['id']for q in shots['captureIssues']}
    first=[r for r in result['trials']if r['id']not in failures]
    plan=read(config)['plan']
    def group(rows):
        return dict(n=len(rows),onTime=sum(1 for r in rows if r['onTime']),
            false=sum(1 for r in rows if r['accepted']and not r['accurate']),
            rejected=sum(1 for r in rows if not r['accepted']),
            slow=sum(1 for r in rows if r['accurate']and not r['onTime']))
    breakdown={}
    for feature in ('density','light'):
        groups={}
        for job,row in zip(plan,result['trials']):
            if job['id']!=row['id']:raise ValueError('Mismatched survey')
            groups.setdefault(str(job[feature]),[]).append(row)
        breakdown[feature]={k:group(v)for k,v in groups.items()}
    done=dict(first=group(first),includingCaptureRetries=group(result['trials']),
         acquisitionFailures=sorted(failures),total=len(names),conditions=breakdown,startup=startup,
         completed=datetime.now(timezone.utc).isoformat(),seal=digest(seal))
    save('sa-survey-'+name,done)
    print('survey',done,flush=True)
if __name__=='__main__':evaluate(sys.argv[1])
