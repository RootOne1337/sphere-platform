"""Paired right-lane test with a camera controller and an inner-lane negative control."""
from Field.outer import *
from Field.separate import warm_drive
from Field.multilight import LightingMap,locate
from Field.evidence import one

def check(tag,guide):
    source_data=read(RUNS/f'{guide}.json')
    meta=read(RUNS/f'{tag}.json');f=RUNS/f'{tag}.npz'
    if 'trace'not in meta:return dict(id=tag,result=meta['result'])
    if digest(f)!=meta['trace']['sha256']:raise ValueError('Different trajectory')
    with road_nav()as nav:ref,survey,_=observe(source_data['survey'],nav)
    plan=Arc(source_data['road'])
    trace=np.load(f)['pose']
    trace=trace[trace[:,14]<plan.total+.1]
    result=inspect(trace,plan,source_data['sections'],survey)
    report=one(tag)
    report.update(lanes=result,reference=guide,planned=source_data['sections'])
    return report

def run():
    assets=LightingMap()
    for name,preset,seed in [('outer-city','fog',613),('outer-long','day',610)]:
        warm_drive(name,preset,'lane-'+name+'-'+preset,seed=seed,bank=assets,detector=locate)
def grade():
    out=[check('proof-dock-1-fog','outer-city'),check('lane-outer-city-fog','outer-city'),check('lane-outer-long-day','outer-long')]
    save('right-lane',dict(revision=REV,cases=out))
    for row in out:print(row['id'],row['result'],row.get('lanes',{}).get('visible'),row.get('lanes',{}).get('outside'),flush=True)
if __name__=='__main__':
    if len(sys.argv)==1:run()
    grade()
