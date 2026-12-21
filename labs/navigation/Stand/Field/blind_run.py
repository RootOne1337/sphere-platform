"""Run preregistered sweeps in a fixed order. Only score after the entire file is closed.
Record the first decision even if it is late, missing or rejected. A restart may append
to a complete prefix, and only if all loader, map and source fingerprints still agree.
"""
from Field import *
from Field.terrain import Terrain,locate_sweep_3d
from Field.validation import calibrate,grade_all,packets
from Field.scorecard import SETS,report
from datetime import datetime,timezone

def source_files():
    files={Path(m.__file__).resolve()for name,m in list(sys.modules.items())
           if (name=='Field'or name.startswith('Field.'))and getattr(m,'__file__',None)}
    files.add(Path(__file__).resolve())
    return {f.name:digest(f) for f in sorted(files)if f.is_relative_to(SOURCE)}
def freeze(tag,version):
    data=RUNS/tag
    ticket=read(RESULTS/f'summary-{tag}-plan.json')
    if digest(data/'plan.json')!=ticket['plan']:raise ValueError('Plan changed')
    keys=read(data/'inputs.json')
    if len(keys)!=SETS[tag]or len({v['id']for v in keys})!=len(keys):raise ValueError('Incomplete test')
    for row in keys:
        if not row['id'].isalnum()or digest(data/(row['id']+'.npz'))!=row['digest']:raise ValueError('Changed files')
    pin=dict(version=version,experiment=tag,map=REV,plan=ticket['plan'],inputs=digest(data/'inputs.json'),
             n=len(keys),source=source_files(),criterion=dict(positionMetres=.5,headingDegrees=3.,targetWithCapture=10.,queryBudget=8.),
             mapFiles={p.name:digest(p)for p in (CACHE/'profiles.q4',CACHE/'horizon-map.q4',CACHE/'exterior-24.rgbd')})
    path=RESULTS/f'summary-seal-{version}-{tag}.json'
    if path.exists():
        installed=read(path)
        if installed['seal']!=pin:raise ValueError('Changed configuration, cannot resume')
    else:
        if any(RUNS.glob(version+'-'+tag+'*')):raise FileExistsError('Refuse to replace an earlier test')
        write(path,dict(seal=pin,utc=datetime.now(timezone.utc).isoformat()))
    return digest(path),[r['id']for r in keys]
def execute(tag='far',version='g7'):
    if (tag,version)not in (('far','g7'),('roam','g8')):raise ValueError('Unknown test')
    if tag=='roam':from Field.sa_store import Live as Bank
    else:Bank=Terrain
    path=RUNS/f'{version}-{tag}.json'
    spool=path.with_suffix('.ndjson')
    for file in (path,spool):
        if file.resolve()!=file.absolute()or file.is_symlink():raise RuntimeError('Unexpected trial target')
    if path.exists():raise FileExistsError('Test already recorded')
    proof,names=freeze(tag,version)
    records=[]
    if spool.exists():
        for line in spool.read_bytes().splitlines():
            row=json.loads(line)
            if row['proof']!=proof or row['id']!=names[len(records)]:raise IOError('Changed trace')
            records.append(dict(id=row['id'],record=row['record']))
    init=time.perf_counter();bank=Bank();startup=scale(time.perf_counter()-init)
    print('fixed',proof,'count',len(names),'resume',len(records),'startup',startup,flush=True)
    with spool.open('ab')as log:
        for i,(name,images)in enumerate(packets(RUNS/tag)):
            if name!=names[i]:raise ValueError('Input order')
            if i<len(records):continue
            if shutil.disk_usage(HOME).free<15*2**30:raise RuntimeError('Disk budget')
            t=time.perf_counter()
            try:
                sweep=calibrate(images,tag)
                cost=time.perf_counter()-t
                pose,scene,result=locate_sweep_3d(bank,sweep,budget=8.-cost)
                result.update(calibration=scale(cost))
                del scene
            except ValueError as ex:result=dict(accepted=False,error=str(ex))
            result.update(total=scale(time.perf_counter()-t))
            # The stream contains decisions only. Evaluation labels are read later.
            row=dict(id=name,record=result)
            buf=json.dumps(dict(**row,proof=proof),separators=(',',':'),allow_nan=False).encode()+b'\n'
            log.write(buf);log.flush();os.fsync(log.fileno())
            records.append(row)
            if (i+1)%10==0:print('processed',i+1,'of',len(names),scale(time.perf_counter()-init),'s',flush=True)
    if len(records)!=len(names):raise RuntimeError('Incomplete trial')
    if any(digest(SOURCE/name)!=sha for name,sha in read(RESULTS/f'summary-seal-{version}-{tag}.json')['seal']['source'].items()):
        raise RuntimeError('Source file changed during inference')
    write(path,records)
    if json.loads(json.dumps(records,allow_nan=False))!=read(path):raise RuntimeError('Invalid record')
    scores=grade_all(tag,records)
    write(path.with_name(path.stem+'-scores.json'),scores)
    summary=report(version,[tag])
    proof_summary=dict(version=version,tag=tag,map=REV,proof=proof,result=digest(path),
         spool=digest(spool),secondsToLoad=startup,secondsWithInputAndIO=scale(time.perf_counter()-init),
         grade=summary['cases'][tag],utc=datetime.now(timezone.utc).isoformat())
    save(f'first-{version}-{tag}',proof_summary)
    print('complete',proof_summary['result'],flush=True)
if __name__=='__main__':execute('roam','g8')if '--roam'in sys.argv else execute()
