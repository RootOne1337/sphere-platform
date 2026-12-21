"""Repeat a short section of the physical course. Not an independent global start."""
from Field.sa_ride import *
from Field.sa_session import run,NATIVE
from Field.sa_wide import select_lens,WideCamera
from Field.sa_hill import ramp
from Field.sa_axis import inspect
from Field.sa_parking import stopped
from Field.sa_smooth import checked
from Field.sa_roads import Streets
from Field.sa_clearance import inspected
from Field.sa_resident import WorldRays
from Field.sa_ride import Ground
from contextlib import closing

def fragment(line,start,end):
    return Arc([line.at(q)for q in np.linspace(start,end,1+math.ceil((end-start)/.45))])

def conduct(name,s=1091.,length=116.,smooth=True,trip='delivery-u',hour=15,adjust=None):
    path=NATIVE/(name+'.json')
    if not re.fullmatch('[a-z0-9-]+',name)or path.exists()or not re.fullmatch('delivery-[a-z0-9-]+',trip):raise ValueError(name)
    setup=preset()[0]
    course=ramp(trip,s)
    setup.update(scenario('bend',course,hour,1,traffic_test=True)[0])
    source=read(NATIVE/(trip+'.json'));base=Arc(source['path'])
    if s<0 or length<25. or s+22.>=base.total:raise ValueError('Invalid section')
    plan=fragment(base,s,min(base.total,s+length));meta=dict(axis=source['meta']['axis'],source=trip)
    with road_nav() as mesh:
        network=Streets(mesh);inspected(network,plan,meta)
        line=checked(network,plan,meta,[])if smooth else plan
        if adjust:line=adjust(network,line,meta)
    p=np.asarray(line.p)
    low=p.min(0);high=p.max(0)
    obs=Observer()
    with closing(WorldRays((low[0]-15.,high[0]+15.,low[1]-15.,high[1]+15.)))as world,run('range',overlay=setup,observe=obs,bone=True,materials=Ground())as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(710)
        select_lens(page,1);cam=WideCamera(page,1)
        cam.get();origin=time.perf_counter()
        keys=[];held=set();rows=[]
        buttons(page,['f'],held,origin,keys);page.wait_for_timeout(120)
        buttons(page,[],held,origin,keys);page.wait_for_timeout(3420)
        t,im=cam.get();cam.riding=True
        t,im=cam.get()
        az=line.heading(0.,2.)
        eye=np.array(line.p[0])+[0.,0.,1.5]
        for h in [az]+[a for a,c in cylinder(world,im,eye,az,TILT,span=135)if c>.055]:
            bike=Rider(world,eye,h)
            if not bike.update(im,t-origin,set())or bike.last['ratio']<.70:continue
            if valid(alignment(world,im,bike.eye,bike.yaw,TILT,384),True):break
        else:
            bike=stopped(cam,world,origin,line.p[0],az)
            if not bike:raise RuntimeError('No valid camera pose on test seat')
        start=scale(time.perf_counter()-origin)
        phase=command(page,cam,bike,line,name,rows,origin,keys,length/2.+8.)
        page.wait_for_timeout(480)
        data=dict(name=name,start=s,meta=meta,reason=phase,label='network',rows=rows,path=line.p,
            transition=start,seed=dict(fromFirstFrame=start),keys=keys,duration=scale(time.perf_counter()-origin),
            **obs.export(origin))
        for row in rows:
            for k,v in row.items():
                if isinstance(v,np.generic):row[k]=v.item()
        write(path,data)
    result=grade(data)
    result.update(trace=digest(path),section=True,source=trip,smoothing=meta.get('smoothing'),clearance=meta['clearance'])
    result['audit']=inspect(name,expected=result['trace'])
    if result['audit']['centrePaint']['overlap']>0:result['arrived']=False
    result.update(recoveries=[r['recovered']for r in rows if 'recovered'in r])
    save('sa-'+name,result)
    print(name,result['arrived'],phase,meta.get('smoothing'),result['crossTrack'],result['audit']['centrePaint'],flush=True)
if __name__=='__main__':
    import argparse
    args=argparse.ArgumentParser()
    args.add_argument('name')
    args.add_argument('--original',action='store_true')
    args.add_argument('--source',default='delivery-u')
    args.add_argument('--start',type=float,default=1091.)
    args.add_argument('--length',type=float,default=116.)
    args.add_argument('--hour',type=int,default=15)
    args.add_argument('--reserve',action='store_true')
    opts=args.parse_args()
    from Field.sa_buffer import improve
    conduct(opts.name,opts.start,opts.length,not opts.original,opts.source,opts.hour,improve if opts.reserve else None)
