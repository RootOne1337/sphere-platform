"""Spatial holdouts with unchanged or independently varied lighting and visibility."""
import argparse
from Field import RESULTS,REV,read,write,digest
from Field.sa_crossover import configuration,HOURS,CONFIG,MANIFEST,propose,Watch,capture_all
from Field.sa_solids import volumes
from Field.sa_kerbs import inputs
from Field.sa_four_climates import source as earlier
from Field.sa_horizon_cohort import source as recent
from Field.sa_paired import evaluate
from Field.sa_compact import search,warm,Compact,get_weights,WEIGHTS,INFO

BATCHES={
    'range':(15,2026122103,HOURS),
    # The same two hours with and without the fog slot yield four paired comparisons.
    'factor':(19,2026122104,((13,1),(13,9),(23,1),(23,9))),
    'season':(23,2026122105,((9,3),(16,7),(21,12),(5,14))),
}


def source(group,block):
    if block not in range(4):raise ValueError('Group index')
    return RESULTS/f'summary-sa-districts-{BATCHES[group][0]+block:02d}.json'


def design(group):
    start,seed,hours=BATCHES[group]
    prior=[CONFIG,MANIFEST,configuration(0),earlier(0),recent(0)]
    prior.extend(source(k,0)for k,v in BATCHES.items()if v[0]<start)
    earlier_positions=[q['start']for path in prior for q in read(path)['plan']]
    earlier_positions.extend(inputs(i)[0]for i in range(48))
    stamp=[digest(p)for p in prior]
    if not source(group,0).exists():
        parent=propose(seed,exclude=earlier_positions,prefix=group+'-a',
                       tag=f'sa-districts-{start:02d}',lights=hours,pool_size=360000,dense_first=True,modes=(1,2),ground=('road','footpath','paving'))
        parent.update(stationModes=[1,2],offset=.42,ground=['road','footpath','paving'],paired=True,group=0,staticBoxes=volumes().info['sha256'],prior=stamp)
        for k,r in enumerate(parent['plan']):r['site']=k
        write(source(group,0),parent)
    base=read(source(group,0))
    if (base['revision']!=REV or base['staticBoxes']!=volumes().info['sha256']or base['seed']!=seed
          or len(base['plan'])!=24 or base['prior']!=stamp or min(q['previous']for q in base['plan'])<100.):
        raise ValueError('Survey identity')
    for b in range(4):
        rows=[]
        for k,r in enumerate(base['plan']):
            if r['site']!=k or volumes().blocked([r['start']]):raise ValueError('Invalid start')
            ix=hours.index(tuple(r['light']))
            rows.append(dict(r,id=f'{group}-{chr(97+b)}-{k:02d}',light=list(hours[(ix+b)%4])))
        item=dict(base,tag=f'sa-districts-{start+b:02d}',group=b,plan=rows)
        path=source(group,b)
        if not path.exists():write(path,item)
        if read(path)!=item:raise ValueError('Design changed')
        print('registered',group,b,len(rows),digest(path)[:16],flush=True)


def capture(group,blocks):
    design(group)
    for block in blocks:
        path=source(group,block)
        capture_all(spec=path,cam_class=Watch)
        if not path.with_name(path.stem+'-packets.json').exists():
            raise ValueError('Incomplete survey group')


def grade(group,version):
    get_weights()
    lights=BATCHES[group][2]
    evaluate(version,method=search,bank_class=Compact,warm=warm,
             config=lambda b:source(group,b),prefix=group,hours=lights,
             external=dict(overlay=digest(INFO),calibration=WEIGHTS,lights=[list(x)for x in lights]))
    get_weights()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('stage',choices=('design','capture','grade'))
    parser.add_argument('group',choices=BATCHES)
    parser.add_argument('--blocks',nargs='+',type=int,choices=range(4))
    parser.add_argument('--version')
    args=parser.parse_args()
    if args.stage=='design':design(args.group)
    elif args.stage=='capture':capture(args.group,args.blocks or range(4))
    elif not args.version:parser.error('Provide a fresh run identifier')
    else:grade(args.group,args.version)
