"""Paired image-only rerun for two zero-signal exterior starts plus two controls."""
from Field.sa_regions import capture_all
from Field.sa_regions_retry import Watch
from Field.sa_water_scope import *
from Field.sa_frontier import source
from Field.sa_compact import cases

TAG='sa-surface-plan-v1'
PLAN=RESULTS/f'summary-{TAG}.json'
PACKETS=PLAN.with_name(PLAN.stem+'-packets.json')

def design():
    sources=[]
    jobs=[]
    for group,i,blocks in [('range',3,range(4)),('factor',2,range(4)),('range',4,[1]),('factor',1,[0])]:
        for block in blocks:
            path=source(group,block)
            site=read(path)['plan'][i]
            ref=site['id']
            jobs.append(dict(site,id='surface-'+ref))
            sources.append(dict(baseline=ref,plan_sha256=digest(path),surface_control=len(jobs)>8))
    trial=dict(tag=TAG,plan=jobs,sources=sources,baseline_water=BASELINE,row=ROW,
        limits='Diagnostic re-capture. Reuse starts and weather from completed cohorts. The first eight inputs were all black there. Last two are exterior controls. No effect on first-pass totals.')
    if PLAN.exists():
        if read(PLAN)!=trial:raise ValueError('Changed design')
    else:write(PLAN,trial)
    return [j['id']for j in jobs]

if __name__=='__main__':
    keys=design()
    if sys.argv[1]=='capture':
        capture_all(spec=PLAN,cam_class=Watch,surface=True)
        if not PACKETS.exists():raise ValueError('Incomplete surface experiment')
    elif sys.argv[1]=='grade':
        if digest(PLAN)!=read(PACKETS)['plan']:raise ValueError('Packet manifest mismatch')
        cases(sys.argv[2],keys)
    elif sys.argv[1]!='design':raise ValueError('Expected design, capture or grade')
