"""Run a bounded series of independent local circuits with one visual index.

Commands contain a fixture id for the offline scene and an ordered list of goals.
The locator has no interface for either. Each attempt starts on a newly booted page.
"""
import argparse,math,re,shutil,time
from Field import HOME,RESULTS,REV,SOURCE,scale,read,write,digest
from Field.sa_delivery import delivery,navigation,NATIVE
from Field.sa_multistop import command
from Field.sa_kerbs import inputs


def checked(value):
    if not isinstance(value,dict)or 'name'not in value:raise ValueError('Each request needs a new id')
    walk=value.get('mode','scooter')=='walk'
    if walk:
        if set(value)-{'name','mode','spawn','hour','weather','go','video'}or not {'spawn','go'}<=set(value):
            raise ValueError('Walking requires a spawn and ordered coordinates')
    elif (value.get('mode','scooter')not in ('scooter','auto')or 'site'not in value or
          set(value)-{'name','site','hour','weather','go','registered','video','mode'}):
        raise ValueError('Unexpected command field')
    key=value['name']
    pattern='walk-'if walk else'delivery-'
    if not isinstance(key,str)or not re.fullmatch(pattern+'[a-z]{1,14}',key):raise ValueError('Bad request id')
    site=value.get('site',0)
    hour=value.get('hour',12)
    weather=value.get('weather',1)
    if any(type(n)is not int for n in (site,hour,weather))or not(0<=site<48 and 0<=hour<24 and 0<=weather<20):
        raise ValueError('Bad fixture, hour or weather')
    if any(type(value.get(k,False))is not bool for k in ('registered','video')):raise ValueError('Bad switch')
    if walk:
        spawn=value['spawn']
        if (not isinstance(spawn,list)or len(spawn)!=4 or
            not all(type(a)in (float,int)and abs(a)<10000. and math.isfinite(a)for a in spawn)
            or abs(spawn[3])>360.):
            raise ValueError('Expected [x,y,z,heading_degrees] for the offline scene')
    if 'go'in value:
        if value.get('registered'):raise ValueError('Choose manual coordinates or a registered route')
        goals=value['go']
    elif value.get('registered'):goals=command(site,bridges=True)
    else:goals=inputs(site)[2]
    if not isinstance(goals,list)or not 1<=len(goals)<=32:raise ValueError('Supply one to 32 stops')
    for goal in goals:
        if not isinstance(goal,list)or len(goal)!=3 or not all(type(a)in (float,int)and abs(a)<10000. and math.isfinite(a) for a in goal):
            raise ValueError('Expected finite [x,y,z] points')
    scene=dict(spawn=spawn)if walk else dict(zone=site,automatic=value.get('mode')=='auto')
    return dict(name=key,hour=hour,weather=weather,goals=goals,video=value.get('video',False),**scene)


def validate(group,items,drive):
    if not isinstance(items,list)or not 1<=len(items)<=20:raise ValueError('Supply 1 to 20 commands')
    if not re.fullmatch('[a-z0-9-]{1,36}',group):raise ValueError('Group name')
    path=RESULTS/f'summary-sa-series-{group}.json'
    if path.exists():raise FileExistsError(path)
    jobs=[checked(v)for v in items]
    if len(set(j['name']for j in jobs))!=len(jobs):raise ValueError('Duplicate request id')
    for j in jobs:
        name=j['name']
        if not drive and j['video']:raise ValueError('Video requires driving')
        if any((NATIVE/f'{name}{z}').exists()for z in ('.json','.webm','-reject.json','-ring.npz'))or (RESULTS/f'summary-sa-{name}.json').exists():
            raise FileExistsError(name)
    return path,jobs


def run(group,items,drive=False,*,flow=False):
    path,jobs=validate(group,items,drive)
    before=time.perf_counter()
    report=dict(map=REV,drive=drive,flow=flow,requests=items,engine=digest(SOURCE/'sa_delivery.py'),rows=[],
        exterior=digest(SOURCE/'sa_water_scope.py'),paced=digest(SOURCE/'sa_paced.py'),
        limits='One warm visual map, independent engine launches. Fixtures create the scene only. Command latency excludes engine launch and index setup. Rejections stay in the denominator.')
    write(path,report)
    with navigation()as resources:
        bank,roads,nav,surface=resources
        report.update(setup=scale(time.perf_counter()-before),index=bank.load)
        print('READY',report['setup'],flush=True)
        for job in jobs:
            name=job['name']
            start=time.perf_counter()
            foot='spawn'in job
            desc=dict(name=name,mode='walk'if foot else'scooter',site=job.get('zone'),hour=job['hour'],weather=job['weather'],arrived=False,planned=False)
            if job.get('automatic'):desc.update(mode='auto',automatic=True)
            try:
                if shutil.disk_usage(HOME).free<(8 if job['video']else 3)*2**30:
                    raise ValueError('Insufficient free space on the lab drive')
                if foot:
                    from Field.sa_walk_command import walk
                    row=walk(**job,resources=resources,prepare_only=not drive)
                else:
                    row=delivery(**job,world=True,network=True,crossings=True,damped=True,strips=True,
                                 compact=True,resources=resources,prepare_only=not drive,exterior=True,paced=True,flow=flow)
                if job.get('automatic'):
                    decision=row['seed']['choice']
                    desc.update(mode=decision['chosen'],choice=decision)
                if drive:
                    if desc['mode']=='walk':desc.update(verifiedPavement=row['verifiedPavement'])
                    desc.update(arrived=row['arrived'],planned=True,reason=row['reason'],visits=len(row['visits']),
                                fix=row['timeToFix'],ready=row['seed']['prepared'],first=row['commandToMove'],
                                error=row['initialError'],report=digest(RESULTS/f'summary-sa-{name}.json'))
                else:
                    desc.update(planned=True,fix=row['seed']['fromFirstFrame'],ready=row['wall'],error=row['error'],plan=row)
            except (TimeoutError,ValueError) as ex:
                desc.update(reason=str(ex)[:250])
                evidence=NATIVE/f'{name}-reject.json'
                if evidence.exists():desc.update(rejected=digest(evidence))
            desc['wall']=scale(time.perf_counter()-start)
            report['rows'].append(desc)
            write(path,report)
            print('JOB',name,desc['planned'],desc.get('fix'),desc.get('ready'),desc.get('first'),desc.get('error'),desc.get('reason'),flush=True)
    report.update(complete=True,seconds=scale(time.perf_counter()-before))
    write(path,report)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('group')
    parser.add_argument('file',help='Name of a JSON request list inside the local missions directory')
    parser.add_argument('--flow',action='store_true',help='Use frame-to-frame motion and parked object checks')
    parser.add_argument('--drive',action='store_true',help='Start the physical offline ride after checking its route')
    opt=parser.parse_args()
    if not re.fullmatch('[a-z0-9-]+[.]json',opt.file):parser.error('Bad mission file name')
    src=HOME/'missions'/opt.file
    if src.resolve()!=src or src.stat().st_size>131072:parser.error('Invalid local mission file')
    report=run(opt.group,read(src),opt.drive,flow=opt.flow)
    if any(not q['planned']or (opt.drive and not q['arrived'])for q in report['rows']):raise SystemExit(2)
