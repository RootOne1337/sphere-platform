"""Second paired cohort, separated from prior user courses and development starts."""
from Field.sa_crossover import configuration,HOURS,CONFIG,MANIFEST,propose,Watch,capture_all
from Field import *
from Field.sa_solids import volumes
from Field.sa_kerbs import inputs

PREFIX='trial'
SEED=2026122101

def source(block):
    if block not in range(4):raise ValueError('Unknown group')
    return RESULTS/f'summary-sa-districts-{block+7:02d}.json'

def design():
    if not source(0).exists():
        old=[row['start']for f in (CONFIG,MANIFEST,configuration(0))for row in read(f)['plan']]
        old.extend(inputs(i)[0]for i in range(48))
        base=propose(SEED,exclude=old,prefix=PREFIX+'-a',tag='sa-districts-07',lights=HOURS)
        base.update(paired=True,group=0,staticBoxes=volumes().info['sha256'])
        for index,row in enumerate(base['plan']):row['site']=index
        write(source(0),base)
    base=read(source(0))
    if (base['revision']!=REV or base['staticBoxes']!=volumes().info['sha256']or base['seed']!=SEED
        or len(base['plan'])!=24 or min(row['previous']for row in base['plan'])<100.):raise ValueError('Unknown survey')
    for block in range(4):
        rows=[]
        for i,p in enumerate(base['plan']):
            if p['site']!=i or volumes().blocked([p['start']]):raise ValueError('Invalid start')
            hour=HOURS.index(tuple(p['light']))
            rows.append(dict(p,id=f'{PREFIX}-{chr(97+block)}-{i:02d}',light=list(HOURS[(hour+block)%4])))
        doc=dict(base,tag=f'sa-districts-{7+block:02d}',group=block,plan=rows)
        path=source(block)
        if not path.exists():write(path,doc)
        if read(path)!=doc:raise ValueError('Changed plan')
        print('registered',block,len(rows),digest(path)[:16])

def capture(blocks):
    design()
    for block in blocks:
        capture_all(spec=source(block),cam_class=Watch)
        if not source(block).with_name(source(block).stem+'-packets.json').exists():
            raise ValueError('Incomplete survey group')

def grade(version):
    from Field.sa_paired import evaluate
    from Field.sa_metre_pose import AllWeather,warm
    from Field.sa_fast import search
    evaluate(version,method=search,bank_class=AllWeather,warm=warm,config=source,prefix=PREFIX)
if __name__=='__main__':
    if sys.argv[1]=='design':design()
    elif sys.argv[1]=='capture':capture(list(map(int,sys.argv[2:]))or range(4))
    elif sys.argv[1]=='grade':grade(sys.argv[2])
    else:raise ValueError('Unknown stage')
