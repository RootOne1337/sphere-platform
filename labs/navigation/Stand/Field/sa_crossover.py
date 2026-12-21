"""Paired, independent camera runs at the same poses. Each location sees all four lights.
The four appearances of a place comprise one site, not four independent starts.
"""
from Field.sa_new_sites import *
HOURS=((13,1),(18,4),(23,8),(7,9))
def configuration(block):
    if block not in range(4):raise ValueError('Unknown group')
    return RESULTS/f'summary-sa-districts-{block+3:02d}.json'
def prepare():
    from Field.sa_solids import volumes
    plans=[configuration(k)for k in range(4)]
    if not plans[0].exists():
        previous=[p['start']for f in (CONFIG,MANIFEST)for p in read(f)['plan']]
        spec=propose(91323140,exclude=previous,prefix='pair-a',tag='sa-districts-03',lights=HOURS)
        spec.update(paired=True,group=0,staticBoxes=volumes().info['sha256'])
        for k,r in enumerate(spec['plan']):r['site']=k
        write(plans[0],spec)
    template=read(plans[0])
    if not template.get('paired')or template['revision']!=REV or template['staticBoxes']!=volumes().info['sha256']:raise ValueError('Unverified hardware or map')
    for j,path in enumerate(plans):
        table=[]
        for q in template['plan']:
            index=HOURS.index(tuple(q['light']))
            name=f'pair-{chr(97+j)}-{q["site"]:02d}'
            table.append(dict(q,id=name,light=list(HOURS[(index+j)%4])))
            if volumes().blocked([q['start']]):raise ValueError('Collision envelope')
        block=dict(template,plan=table,group=j,tag=f'sa-districts-{j+3:02d}')
        if not path.exists():write(path,block)
        if read(path)!=block:raise ValueError('Different crossover design')
    print('sealed',len(plans),len(template['plan']),*[digest(p)[:12]for p in plans],flush=True)

if __name__=='__main__':
    prepare()
    if sys.argv[1:]!=['plan']:
        for block in (list(map(int,sys.argv[1:]))or list(range(4))):
            capture_all(spec=configuration(block),cam_class=Watch)
            path=RESULTS/f'summary-sa-districts-{block+3:02d}-packets.json'
            if not path.exists():raise RuntimeError('A camera packet is missing')
