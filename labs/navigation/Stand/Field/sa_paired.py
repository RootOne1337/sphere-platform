"""One sealed crossover evaluation. Never read a grading trace until the last decision.
The four observations at the same site form a block. Comparisons are paired, not i.i.d.
"""
from Field import *
from Field.sa_crossover import configuration,HOURS
from Field.sa_session import NATIVE
from Field.sa_campaign import summarize,decide_case
from Field.sa_warm import prime,Global,search
from contextlib import closing
from datetime import datetime,timezone
import re

def survey(*,config=configuration,prefix='pair'):
    groups=[];records=[];problems=set()
    for block in range(4):
        path=config(block)
        packets=path.with_name(path.stem+'-packets.json')
        manifest=read(packets)
        if manifest['plan']!=digest(path)or len(manifest['packets'])!=24:
            raise ValueError('Survey integrity')
        groups.append(dict(source=packets.name,digest=digest(packets)))
        for k,r in enumerate(manifest['packets']):
            expected=f'{prefix}-{chr(97+block)}-{k:02d}'
            if r['id']!=expected or digest(NATIVE/(expected+'-ring.npz'))!=r['sha256']:
                raise ValueError('Unregistered camera packet')
            records.append((expected,r['sha256']))
        problems.update(r['id']for r in manifest['captureIssues'])
    if len(set(q[1]for q in records))!=96:raise ValueError('Duplicate camera samples')
    return groups,records,problems

def seal(version,method,bank_class,groups,records,external):
    if not re.fullmatch('[a-z0-9-]+',version):raise ValueError('Invalid experiment identifier')
    files=sorted(f for f in SOURCE.glob('*.py') if f.name not in ('board.py','board_test.py','sa_panel.py'))
    files.extend(sorted(SOURCE.glob('*.cl')))
    code={p.name:digest(p)for p in files}
    profile=dict(files=code,blocks=groups,map=REV,run=version,bank=bank_class.__name__,
               method=method.__name__,thresholds=dict(metres=2.,degrees=5.,seconds=10.),
               material=external)
    path=RESULTS/f'summary-registered-{version}.json'
    if path.exists():
        if read(path)!=profile:raise ValueError('The experiment or sources have changed')
    else:
        if any((NATIVE/f'{key}-{version}.json').exists()for key,_ in records):raise ValueError('Previous answers exist')
        write(path,profile)
    return path,code

def counts(rows):
    confirmed=[r for r in rows if r['accepted']]
    right=[r for r in confirmed if r['accurate']]
    return dict(n=len(rows),onTime=sum(r['onTime']for r in rows),accurate=len(right),
        wrong=len(confirmed)-len(right),rejected=len(rows)-len(confirmed),
        totalSeconds=stats([r['combined']for r in rows]),confirmedSeconds=stats([r['combined']for r in right]),
        metres=stats([r['error']for r in right]),degrees=stats([r['degrees']for r in right]))

def analyse(version,trial,problems,*,config=configuration,hours=HOURS):
    if len(hours)!=4 or len(set(hours))!=4:raise ValueError('Four different exposures required')
    jobs={}
    for i in range(4):
        for j in read(config(i))['plan']:jobs[j['id']]=j
    if len(jobs)!=96 or set(jobs)!={r['id']for r in trial}or len(trial)!=96:raise ValueError('Unmatched observations')
    codes={p:i for i,p in enumerate(hours)}
    conditions={k:[]for k in range(4)}
    sites={k:{}for k in range(24)}
    densities={}
    for r in trial:
        job=jobs[r['id']]
        k=job['site'];j=codes[tuple(job['light'])]
        if j in sites[k]:raise ValueError('Second observation under the same condition')
        conditions[j].append(r)
        densities.setdefault(job['density'],[]).append(r)
        sites[k][j]=r
    first=[r for r in trial if r['id']not in problems]
    paired=[];matrix=[]
    for site,block in sites.items():
        starts={(tuple(jobs[r['id']]['start']),jobs[r['id']]['yaw'])for r in block.values()}
        if len(block)!=4 or len(starts)!=1:raise ValueError('Unpaired starts')
        order=[block[j]for j in range(4)]
        ok=[r['onTime']and r['id']not in problems for r in order]
        matrix.append(ok)
        paired.append(dict(site=site,ids=[r['id']for r in order],first=ok,completed=sum(ok)))
    matrix=np.asarray(matrix,bool)
    contrasts=[]
    for i in range(4):
        for j in range(i+1,4):
            a=matrix[:,i];b=matrix[:,j]
            contrasts.append(dict(first=i,second=j,both=int((a&b).sum()),firstOnly=int((a&~b).sum()),
                            secondOnly=int((~a&b).sum()),neither=int((~a&~b).sum())))
    def compare(rows):
        usable=[r for r in rows if r['id']not in problems]
        return dict(total=len(rows),first=counts(usable),acquisitionFailures=len(rows)-len(usable),afterRetry=counts(rows))
    return dict(version=version,sites=24,packets=96,first=counts(first),acquisitionFailures=sorted(problems),
        afterRetry=counts(trial),always=int(matrix.all(1).sum()),never=int((~matrix.any(1)).sum()),
        exposures=[dict(hour=h,weather=w,**compare(conditions[i]))for i,(h,w)in enumerate(hours)],
        density={k:compare(v)for k,v in densities.items()},siteResults=paired,contrasts=contrasts,
        limits='Paired offline captures. The same 24 starting poses recur four times. Compare joint time/weather regimes. First-pass numerator excludes retries and denominator includes all attempts. Warm total includes rotation, frame decoding and search. No in-game deployment claim.')

def evaluate(version,method=search,bank_class=Global,external=None,warm=prime,*,config=configuration,prefix='pair',hours=HOURS):
    groups,records,problems=survey(config=config,prefix=prefix)
    tag='sa-paired-'+version
    if (RESULTS/f'summary-{tag}.json').exists():raise FileExistsError(tag)
    path,code=seal(version,method,bank_class,groups,records,external)
    tick=time.perf_counter()
    with closing(bank_class())as bank:
        warm(bank)
        duration=scale(time.perf_counter()-tick)
        for key,sha in records:
            dest=NATIVE/f'{key}-{version}.json'
            if dest.exists():
                if read(dest).get('source')!=sha:raise ValueError('Decision source changed')
                continue
            if digest(NATIVE/f'{key}-ring.npz')!=sha:raise ValueError('Image changed')
            decide_case(bank,key,version,method)
            data=read(dest)
            data['source']=sha
            write(dest,data)
    if any(digest(SOURCE/k)!=v for k,v in code.items()):raise RuntimeError('Source changed during evaluation')
    if survey(config=config,prefix=prefix)!=(groups,records,problems):raise ValueError('Source changed')
    if not all((NATIVE/f'{k}-{version}.json').exists()for k,_ in records):raise ValueError('Incomplete run')
    # No observation, intended site, environmental label or physical pose is graded before this barrier.
    report=summarize(version,[k for k,_ in records])
    result=analyse(version,report['trials'],problems,config=config,hours=hours)
    result.update(registration=digest(path),startup=duration,completed=datetime.now(timezone.utc).isoformat())
    save(tag,result)
    print('paired',result['first'],result['always'],result['never'],flush=True)
    return result
if __name__=='__main__':evaluate(sys.argv[1])
