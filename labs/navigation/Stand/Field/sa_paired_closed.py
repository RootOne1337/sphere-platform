"""Close an already sealed set without altering decisions, times or the evaluation denominator."""
from Field.sa_paired import NATIVE,RESULTS,SOURCE,REV,survey,analyse
from Field.sa_benchmark import grade
from Field import read,save,digest,scale,sys
from datetime import datetime,timezone

def finalize(version,startup):
    groups,records,problems=survey()
    stamp=RESULTS/f'summary-registered-{version}.json'
    sig=read(stamp)
    if sig['blocks']!=groups or sig['map']!=REV or sig['run']!=version:raise ValueError('Different source')
    if any(digest(SOURCE/k)!=v for k,v in sig['files'].items()):raise ValueError('Experiment changed')
    if (RESULTS/f'summary-sa-paired-{version}.json').exists():raise FileExistsError(version)
    for n,h in records:
        if read(NATIVE/f'{n}-{version}.json')['source']!=h:raise ValueError('Different decision')
    rows=[];exceptions=[]
    for n,h in records:
        try:rows.append(grade(n,version))
        except ValueError as ex:
            if str(ex)!='No attached camera':raise
            # A refusal made without valid camera data never counts as a success.
            path=NATIVE/f'{n}-{version}.json'
            o=read(path);truth=read(NATIVE/f'{n}-truth.json')
            if o['response']['accepted']or o['response']['fix']or truth['source']!=h:raise
            rows.append(dict(id=n,packet=h,decision=digest(path),scan=truth['seconds'],processing=o['time'],
                       combined=scale(o['time']+truth['seconds']),accepted=False,calibration=None,bridged=0,
                       attempts=len(o['response']['attempts']),accurate=False,onTime=False,invalidCamera=True))
            exceptions.append(dict(id=n,reason=str(ex),calibration=o['preparation']))
    result=analyse(version,rows,problems)
    result.update(registration=digest(stamp),startup=startup,completed=datetime.now(timezone.utc).isoformat(),
        grading=dict(program=digest(SOURCE/'sa_paired_closed.py'),exceptions=exceptions,
           method='Preserve all original outcomes. An unmounted initial frame with no returned position remains a failed start. Startup is logged warm time.'))
    save('sa-global-'+version,dict(version=version,packets=len(rows),resolved=sum(p['accurate']for p in rows),
        onTime=sum(p['onTime']for p in rows),wrong=sum(p['accepted']and not p['accurate']for p in rows),
        rejected=sum(not p['accepted']for p in rows),trials=rows,limits=result['limits']))
    save('sa-paired-'+version,result)
    print(result['first'],result['always'],result['never'])
if __name__=='__main__':finalize(sys.argv[1],float(sys.argv[2]))
