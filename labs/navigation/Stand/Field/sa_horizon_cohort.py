"""New spatial holdout for the skyline search, with all four weather slots per location."""
from Field import *
from Field.sa_crossover import configuration,HOURS,CONFIG,MANIFEST,propose,Watch,capture_all
from Field.sa_solids import volumes
from Field.sa_kerbs import inputs
from Field.sa_four_climates import source as earlier
from Field.sa_paired import evaluate
from Field.sa_metre_pose import Horizon,warm
from Field.sa_fast import search
from Field.sa_split_index import INFO

PREFIX='climate'
SEED=2026122102
def source(i):
    if i not in range(4):raise ValueError('Unknown group')
    return RESULTS/f'summary-sa-districts-{11+i:02d}.json'

def design():
    if not source(0).exists():
        old=[row['start']for f in (CONFIG,MANIFEST,configuration(0),earlier(0))for row in read(f)['plan']]
        old.extend(inputs(i)[0]for i in range(48))
        base=propose(SEED,exclude=old,prefix=PREFIX+'-a',tag='sa-districts-11',lights=HOURS,pool_size=240000)
        base.update(paired=True,group=0,staticBoxes=volumes().info['sha256'])
        for index,row in enumerate(base['plan']):row['site']=index
        write(source(0),base)
    base=read(source(0))
    if (base['revision']!=REV or base['staticBoxes']!=volumes().info['sha256']or base['seed']!=SEED
        or len(base['plan'])!=24 or min(row['previous']for row in base['plan'])<100.):raise ValueError('Survey identity')
    for block in range(4):
        rows=[]
        for i,p in enumerate(base['plan']):
            if p['site']!=i or volumes().blocked([p['start']]):raise ValueError('Invalid start')
            hour=HOURS.index(tuple(p['light']))
            rows.append(dict(p,id=f'{PREFIX}-{chr(97+block)}-{i:02d}',light=list(HOURS[(hour+block)%4])))
        doc=dict(base,tag=f'sa-districts-{11+block:02d}',group=block,plan=rows)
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
    evaluate(version,method=search,bank_class=Horizon,warm=warm,config=source,prefix=PREFIX,external=digest(INFO))

def calibrated(version,*,development=False):
    from Field.sa_adaptive import Adaptive,WEIGHTS,get_weights
    get_weights()
    evaluate(version,method=search,bank_class=Adaptive,warm=warm,config=earlier if development else source,
            prefix='trial'if development else PREFIX,external=dict(overlay=digest(INFO),calibration=WEIGHTS))
    get_weights()

if __name__=='__main__':
    if sys.argv[1]=='design':design()
    elif sys.argv[1]=='capture':capture(list(map(int,sys.argv[2:]))or range(4))
    elif sys.argv[1]=='grade':grade(sys.argv[2])
    elif sys.argv[1]=='development':calibrated(sys.argv[2],development=True)
    elif sys.argv[1]=='blind':calibrated(sys.argv[2])
    else:raise ValueError('Unknown stage')
