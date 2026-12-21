"""Independent camera packets from real movement physics in the supplied test engine.
The evaluation log and initial spawn coordinates never enter the visual locator.
"""
from Field.sa_campaign import *
from Field.walknet import landmarks
from Field.sa_pavement import type_at
from Field.sa_transfers import surface_height
import shutil
from datetime import datetime,timezone

TAG='sa-districts-01'
CONFIG=RESULTS/f'summary-{TAG}.json'
LIGHTS=((12,1),(8,9),(22,8),(17,4))
REGIMES=('sparse','medium','dense')
def propose(seed=183040736,*,exclude=(),prefix='district',tag=TAG,lights=LIGHTS,pool_size=40000,dense_first=False,modes=(2,),ground=('footpath','paving')):
    rng=np.random.default_rng(seed)
    plan=[]
    previous=[p[:2].tolist()for p in fixtures()]
    for group in ('far','roam','unseen'):
        previous.extend(p['pos'][:2]for p in read(RUNS/group/'plan.json')['cases'])
    previous.extend([[-1371.,2525.],[-2902.,2511.]])
    previous.extend(p[:2]for p in exclude)
    zone=np.asarray(previous)
    with np.load(WORLD/'stations.npz',allow_pickle=False)as data:
        xyz=data['xyz'];ids=np.flatnonzero(np.isin(data['modes'],modes))
        pool=xyz[rng.choice(ids,size=min(len(ids),pool_size),replace=False)].astype('d')
    centres=landmarks()
    density=centres.query_ball_point(pool[:,:2],85.,return_length=True)
    label=np.select([density<=12,density>=57],[0,2],default=1)
    groups=[list(np.where(label==i)[0])for i in range(3)]
    sequence=[(i,j)for i in range(3)for j in range(4)]*2
    rng.shuffle(sequence)
    if dense_first:sequence.sort(key=lambda slot:-slot[0])
    from Field.sa_solids import volumes
    blocks=volumes()
    with walking_mesh()as nav,pavement(nav)as surface:
        for i,j in sequence:
            while groups[i]:
                index=groups[i].pop()
                raw=pool[index].copy();raw[:2]+=rng.uniform(-.42,.42,2)
                if np.linalg.norm(zone-raw[:2],axis=1).min()<100:continue
                if any(xy(e['start'],raw)<220. for e in plan):continue
                if dense_first:
                    nearby=centres.query_ball_point(raw[:2],85.,return_length=True)
                    if (0 if nearby<=12 else 2 if nearby>=57 else 1)!=i:continue
                    density[index]=nearby
                try:start=surface_height(nav,raw)
                except ValueError:continue
                yaw=rng.uniform(-math.pi,math.pi)
                try:edge=surface_height(nav,raw+.38*bearing(yaw))
                except ValueError:continue
                if blocks.blocked([start,edge]):continue
                access=surface._measure(start,edge,samples=6)
                if access['bodyIntersections']or not all(type_at(p)in ground for p in access['profile']):continue
                plan.append(dict(id=f'{prefix}-{len(plan):02d}',start=start,light=list(lights[j]),density=REGIMES[i],
                     nearby=int(density[index]),yaw=scale(yaw),optics=1,previous=scale(np.linalg.norm(zone-raw[:2],axis=1).min())))
                if dense_first:plan[-1]['surface']=type_at(access['profile'][0])
                break
            else:raise ValueError('Insufficient sites '+str(i)+' after '+str(len(plan))+' placements')
    return dict(tag=tag,revision=REV,seed=seed,plan=plan,
        densityDefinition='Large object centres within 85 m. Sparse up to 12, dense from 57. Sites separated by at least 220 m.',
        thresholds=dict(seconds=10.,xy=2.,heading=5.),engine='Local desktop test runtime with mobile tables. No Android world or traffic.',
        method='No catalogue or current pose. Camera at first accepted sweep timestamp. Warm map. Sum of actual look-around and subsequent processing.')
def register():
    if not CONFIG.exists():write(CONFIG,propose())
    spec=read(CONFIG)
    if spec['revision']!=REV or spec['tag']!=TAG or len(spec['plan'])!=24:raise ValueError('Campaign identity')
    return spec['plan']

def camera_only(job,cam_class=Camera,*,surface=False):
    name=job['id']
    if surface!=name.startswith('surface-'):raise ValueError('Surface diagnostics require a unique namespace')
    if (NATIVE/f'{name}-truth.json').exists():
        if read(NATIVE/f'{name}-truth.json')['source']!=digest(NATIVE/f'{name}-ring.npz'):raise ValueError('Source changed')
        return
    fixture=read(SOURCE_GAME/'sphere-route.json')
    # Only an isolated camera start, no steering target or parked bike at the capture site.
    start=job['start'];fixture['start']=start
    head=(np.asarray(start)+.4*bearing(job['yaw'])).tolist()
    leg=fixture['legs'][0];leg['path']=[start,head,fixture['vehicle']];leg['length']=length(leg['path'])
    setup=preset()[0]
    setup.update(scenario('regions',fixture,*job['light'],traffic_test=True)[0])
    obs=Observer()
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground(),surface=surface)as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(800)
        select_lens(page,1);cam=cam_class(page)
        cam.get();tic=time.perf_counter()
        frames,stamps,dt=photograph(page,cam)
        page.wait_for_timeout(170)
        save_packet(name,frames,stamps,dt,obs,tic)
        print('CAPTURED',name,dt,len(frames),flush=True)

def capture_all(lo=0,end=24,*,spec=CONFIG,cam_class=Camera,surface=False):
    jobs=register()if spec==CONFIG else read(spec)['plan']
    tag=read(spec)['tag']
    problems=RUNS/(tag+'-capture-issues.json')
    issues=read(problems)if problems.exists()else []
    for j in jobs[lo:end]:
        if shutil.disk_usage(HOME).free<15*2**30:raise RuntimeError('Free space below 15 GiB')
        count=sum(1 for entry in issues if entry['id']==j['id'])
        while count<2:
            try:camera_only(j,cam_class,surface=surface)
            except (TimeoutError,ValueError)as exc:
                count+=1
                issues.append(dict(id=j['id'],attempt=count,reason=str(exc)[:180],phase='capture'))
                write(problems,issues)
                print('CAPTURE FAILED',j['id'],count,str(exc)[:120],flush=True)
            else:break
    if not all((NATIVE/f"{j['id']}-truth.json").exists() for j in jobs):return
    rows=[]
    for j in jobs:
        path=NATIVE/(j['id']+'-ring.npz')
        meta=read(NATIVE/f"{j['id']}-truth.json")
        if digest(path)!=meta['source']:raise ValueError('Packet changed')
        rows.append(dict(id=j['id'],sha256=meta['source'],seconds=meta['seconds'],bytes=path.stat().st_size))
    manifest=dict(plan=digest(spec),packets=rows,captureIssues=issues,bytes=sum(q['bytes']for q in rows))
    p=RESULTS/f'summary-{tag}-packets.json'
    if p.exists()and read(p)!=manifest:raise ValueError('First captures changed')
    if not p.exists():write(p,manifest)
    print('complete',len(rows),manifest['bytes'],flush=True)
if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='plan':
        items=register();print('registered',len(items),min(q['previous']for q in items))
    else:capture_all(*map(int,sys.argv[1:]))
