"""Paired blind and short-list tests. The evaluator alone may read the recorded camera state."""
from Field.sa_wide import *
from Field.sa_benchmark import summarize,FIRST
from Field.arc import Arc

SCHEMA='sa-offset-a'
LIGHT=[(6,4),(12,1),(8,9),(22,8),(17,4),(13,9),(1,8)]
def spec():
    rng=np.random.default_rng(202612203)
    jobs=[]
    for tour in (0,1):
        for i,k in enumerate(FIRST):
            h,w=LIGHT[(i+tour*3)%len(LIGHT)]
            offset=rng.uniform(.51,.91)if tour==0 else rng.uniform(1.09,1.67)
            yaw=rng.uniform(-math.pi,math.pi)
            jobs.append(dict(id=f'offset-{len(jobs):02d}',fixture=k,light=[h,w],
                        metres=scale(offset),yaw=scale(yaw),optics=1))
    return dict(schema=SCHEMA,plan=jobs,thresholds=dict(degrees=5,metres=2,seconds=10),
        limitations='Two altered poses near each of seven laboratory starts. The map and districts have been seen. The matcher cannot see location, pose, scenario, weather or engine telemetry. No Android coverage claim.')

def build_case(job):
    k=job['fixture']
    fixture=getroute(cases[k][0])if k!='yard'else read(SOURCE_GAME/'sphere-route.json')
    leg=fixture['legs'][0];arc=Arc(leg['path'])
    start=arc.at(job['metres'])
    forward=start+.14*bearing(job['yaw'])
    fixture['start']=np.asarray(start).tolist()
    leg['path']=[fixture['start'],forward.tolist(),*leg['path'][1:]]
    return fixture

def collect_job(job):
    name=job['id']
    if (NATIVE/f'{name}-truth.json').exists():
        if read(NATIVE/f'{name}-truth.json')['source']!=digest(NATIVE/f'{name}-ring.npz'):raise ValueError(name)
        return
    fixture=build_case(job);setup=preset()[0]
    setup.update(scenario('offset',fixture,*job['light'],traffic_test=True)[0])
    obs=Observer()
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground())as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(810)
        select_lens(page,job['optics'])
        cam=Camera(page);cam.get();tic=time.perf_counter()
        images,times,elapsed=photograph(page,cam)
        page.wait_for_timeout(150)
        save_packet(name,images,times,elapsed,obs,tic)
        print('CAPTURED',name,elapsed,len(images),flush=True)

def seal():
    file=RESULTS/f'summary-{SCHEMA}.json'
    if file.exists():
        if read(file)!=spec():raise ValueError('Different plan')
    else:save(SCHEMA,spec())
    return read(file)['plan']

def obtain():
    for job in seal():collect_job(job)

def decide_case(bank,name,version,search='places',optics=1):
    if not re.fullmatch('[a-z0-9-]+',version):raise ValueError(version)
    dest=NATIVE/f'{name}-{version}.json'
    if dest.exists():raise FileExistsError(dest)
    tic=time.perf_counter()
    frames,times=packet(name)
    try:sw,cal=raw_sweep(frames,times,optics)
    except ValueError as ex:
        cal=dict(coverageGap=None,exception=str(ex))
        out=dict(accepted=False,fix=None,attempts=[],reason='unconnected arc')
    else:
        if search=='world':
            _,_,out=locate_sweep_3d(bank,sw,budget=max(1.,6.05-(time.perf_counter()-tic)),early=False)
        elif search=='places':
            _,_,out=bank.locate(sw)
        else:
            _,_,out=search(bank,sw)
    elapsed=scale(time.perf_counter()-tic)
    write(dest,dict(preparation=cal,time=elapsed,response=out))
    print('DECISION',name,version,elapsed,out['accepted'],len(out['attempts']),flush=True)

def evaluate(version,mode):
    jobs=seal();names=[j['id']for j in jobs]
    if not all((NATIVE/f'{name}-ring.npz').exists()for name in names):raise ValueError('Missing packet')
    if mode=='places':bank=Places(fixtures())
    elif mode=='world':bank=World()
    else:raise ValueError('Unknown mode')
    for name in names:
        decide_case(bank,name,version,mode)
    group=summarize(version,names)
    return group

if __name__=='__main__':
    if sys.argv[1]=='collect':obtain()
    elif sys.argv[1]=='verify':evaluate(sys.argv[2],sys.argv[3])
    elif sys.argv[1]=='plan':
        for job in seal():
            scene=build_case(job)
            print(job['id'],np.round(scene['start'],2),job['light'],flush=True)
