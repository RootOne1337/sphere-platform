"""One-pass road planning benchmark with coordinates and complete geometry fingerprints."""
from Field import *
from Field.sa_multistop import command,TASKS,INCLINE,RETURNS,BRIDGES
from Field.sa_kerbs import road_nav,walking_mesh,pavement,inputs,volumes
from Field.sa_corridors import NetworkAlternatives
from Field.sa_checks import prime
from Field.sa_delivery import road_plan
from Field.sa_clearance import passes
import hashlib,re

WATCH=('sa_delivery.py','sa_corridors.py','sa_checks.py','sa_span_batch.py','sa_clearance.py','arc.py',
    'bike_line.py','road_marks.py','sa_relax.py','sa_smooth.py','sa_buffer.py','sa_lineclear.py','sa_roads.py','sa_dispatch.py')

def fingerprint(value):
    return hashlib.sha256(json.dumps(value,allow_nan=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def run(tag,against=None):
    if not all(re.fullmatch('[a-z0-9-]+',s)for s in (tag,against or 'empty')):raise ValueError('Run name')
    path=RESULTS/f'summary-sa-route-clock-{tag}.json'
    if path.exists():raise FileExistsError(tag)
    sources=[INCLINE,RETURNS,BRIDGES,TASKS]
    jobs=[j['id']for src in sources for j in read(src)['cases']if j['ready']]
    if len(jobs)!=len(set(jobs)):raise ValueError('Duplicate task')
    data=dict(commands=[digest(f) for f in sources],rows=[],engine={k:digest(SOURCE/k)for k in WATCH},
        limits='Time to plan only, one worker with preloaded static data. No camera, no simulator or mobile device. Complete trajectory including both walking legs compared by SHA-256.')
    if (SOURCE/'sa_road_bulk.py').exists():data['engine']['sa_road_bulk.py']=digest(SOURCE/'sa_road_bulk.py')
    if against:
        prior=RESULTS/f'summary-sa-route-clock-{against}.json'
        old=read(prior)
        if old['commands']!=data['commands']or jobs!=[r['site']for r in old['rows']]:raise ValueError('Different route requests')
        data.update(previous=digest(prior))
    volumes()
    with road_nav()as mesh,walking_mesh()as nav,pavement(nav)as surface:
        roads=NetworkAlternatives(mesh)
        prime(roads.mesh)
        for i,k in enumerate(jobs):
            start,vehicles,_=inputs(k)
            goals=command(k,bridges=True)
            before=time.perf_counter()
            itinerary,line,meta=road_plan(roads,nav,surface,np.asarray(start),vehicles,goals)
            seconds=scale(time.perf_counter()-before)
            if not passes(meta['clearance']):raise ValueError('Footprint failed')
            check=dict(site=k,goals=len(goals),vehicle=meta['vehicleIndex'],metres=scale(line.total),
                       path=fingerprint(itinerary),clearance=fingerprint(meta['clearance']),points=len(line.p))
            if against and not all(old['rows'][i][key]==v for key,v in check.items()):
                raise ValueError('Changed plan on '+str(k)+' '+str([key for key,v in check.items()if old['rows'][i][key]!=v]))
            check.update(seconds=seconds,planning=meta['planning'],smooth=meta['smoothing']['seconds'],
                         reserve=meta['reserve']['seconds'],inspected=meta['preflight'])
            data['rows'].append(check)
            print('PLAN',k,check['metres'],seconds,flush=True)
    data['seconds']=stats([r['seconds']for r in data['rows']])
    data['total']=scale(sum(r['seconds']for r in data['rows']))
    write(path,data)
    print(tag,data['seconds'],data['total'],flush=True)
if __name__=='__main__':
    import psutil
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    run(*sys.argv[1:])
