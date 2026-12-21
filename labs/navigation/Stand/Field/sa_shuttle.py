"""Local visibility regression. Spawn at the parked scooter and grade from a separate log."""
from Field.sa_ride import *
from Field.sa_wide import select_lens,WideCamera,forward,OPTICS
from Field.sa_resident import WorldRays
from contextlib import closing

def section(source,start,metres):
    line=Arc(read(NATIVE/f'{source}.json')['path'])
    if start<0 or start+metres>line.total or metres<25:raise ValueError((start,metres))
    route=read(SOURCE_GAME/'sphere-route.json')
    ride=Arc([line.at(q)for q in np.linspace(start,start+metres,math.ceil(metres/.75)+1)])
    bike=np.array(ride.p[0]);heading=ride.heading(0.,2.)
    foot=(bike-.55*bearing(heading)+1.08*bearing(heading+math.pi/2)).tolist()
    end=(np.array(ride.p[-1])+bearing(ride.heading(ride.total)+.45)*6.).tolist()
    paths=[[foot,bike.tolist()],ride.p,[ride.p[-1],end]]
    route.update(start=foot,vehicle=bike.tolist(),end=end)
    for leg,q in zip(route['legs'],paths):leg.update(path=q,length=length(q))
    return route,ride

def local(line,threads=5):
    q=np.asarray(line.p)
    a,b=q.min(0)[:2]-153.;c,d=q.max(0)[:2]+153.
    scene=WorldRays((a,c,b,d),threads=threads)
    scene.corridor=dict(reuse='static')
    return scene

def sample(page,cam,seconds,origin):
    held=set();changes=[];ticks=[];images=[]
    start=time.perf_counter()
    try:
        for i in range(math.ceil(seconds/.07)):
            aim=start+i*.07
            remaining=aim-time.perf_counter()
            if remaining>.002:page.wait_for_timeout(int(remaining*1000))
            stamp,_=cam.get();t=stamp-start
            ticks.append([round(stamp-origin,6),sorted(held)])
            images.append(cam.observed[0])
            on=.15<t<1.38 or (t>=2.1 and (t-2.1)%1.04<.26)
            if t>seconds-1.:on=False
            buttons(page,['w']if on else ['s']if t>seconds-.48 else [],held,origin,changes)
            if t>=seconds:break
    finally:buttons(page,[],held,origin,changes)
    return dict(ticks=ticks,changes=changes,elapsed=scale(time.perf_counter()-start)),images

def capture(tag,source,start,metres,hour=12,weather=1,seconds=9.):
    if not all(re.fullmatch('[a-z0-9-]+',n)for n in (tag,source))or not 2.<=seconds<=15.:raise ValueError(tag)
    dest=NATIVE/f'{tag}.npz'
    if any((NATIVE/f'{tag}{ext}').exists()for ext in ('.npz','.json','-score.json')):raise FileExistsError(tag)
    route,line=section(source,start,metres)
    setup=preset()[0];setup.update(scenario('diagnostic',route,hour,weather,traffic_test=True)[0])
    obs=Observer()
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground())as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(720);select_lens(page,1)
        cam=WideCamera(page,1);cam.get();page.keyboard.press('f',delay=122);page.wait_for_timeout(3400)
        cam.riding=True;cam.get()
        origin=time.perf_counter()
        data,images=sample(page,cam,seconds,origin)
        page.wait_for_timeout(240)
        log=obs.export(origin)
    data.update(name=tag,source=source,start=start,path=line.p,hour=hour,weather=weather)
    s=np.asarray([u for u in log['skeleton']if u[0]>=0])
    print('post-run audit',len(s),'seated',int(s[:,11].sum()),'first',s[0,2:5],'last',s[-1,2:5],flush=True)
    if not (s[:,11]==1).all():raise RuntimeError('No valid scooter trial')
    np.savez(dest,**{'v%d'%i:cv2.imencode('.png',a,[cv2.IMWRITE_PNG_COMPRESSION,1])[1]for i,a in enumerate(images)})
    write(NATIVE/f'{tag}.json',data)
    write(NATIVE/f'{tag}-score.json',log)
    print(tag,len(images),dest.stat().st_size,flush=True)

def snapshots(tag):
    data=read(NATIVE/f'{tag}.json')
    with np.load(NATIVE/f'{tag}.npz',allow_pickle=False)as f:
        images=[cv2.imdecode(f['v%d'%i],1) for i in range(len(data['ticks']))]
    return data,images

def drive(factory,line,scene,ticks,images):
    rider=factory(scene,np.array(line.p[0])+[0.,0.,1.5],line.heading(0.,2.))
    rows=[]
    for (t,keys),im in zip(ticks,images,strict=True):
        rider.update(forward(im,1,True),t,set(keys),(im,OPTICS[1][0]))
        rows.append(rider.last)
    return rows

def assess(tag,rows):
    s=read(NATIVE/f'{tag}-score.json')['skeleton']
    out=evaluate(rows,s)
    misses=[r['t']for r in rows if not r['accepted']]
    out.update(firstMiss=min(misses)if misses else None,refused=len(misses))
    return out

def replay_sample(tag,factory=Rider):
    data,images=snapshots(tag);line=Arc(data['path'])
    with closing(local(line))as scene:
        rows=drive(factory,line,scene,data['ticks'],images)
    out=assess(tag,rows)
    print(tag,factory.__name__,out,flush=True)
    return rows,out

def loop(tag,source,start,metres,hour=12,weather=1,*,motion=False,evidence=False):
    """Local closed-loop regression, with a known parking place. No global-search credit."""
    if motion:
        from Field import sa_approach as sa_strip_ncc
        from Field.sa_paced import Paced as Damp
    else:
        from Field.sa_damped import Damp
        from Field import sa_strip_ncc
    if not all(re.fullmatch('[a-z0-9-]+',n)for n in (tag,source)):raise ValueError(tag)
    if (NATIVE/f'{tag}.json').exists():raise FileExistsError(tag)
    route,line=section(source,start,metres)
    setup=preset()[0];setup.update(scenario('diagnostic',route,hour,weather,traffic_test=True)[0])
    obs=Observer()
    sa_strip_ncc.preload()
    with closing(local(line))as scene,run('range',overlay=setup,observe=obs,bone=True,materials=Ground())as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(720);select_lens(page,1)
        cam=WideCamera(page,1,sensor=motion);cam.get();page.keyboard.press('f',delay=122);page.wait_for_timeout(3400)
        cam.riding=True;cam.damping=Damp()
        if motion:cam.strips=sa_strip_ncc
        origin=time.perf_counter()
        expected=np.array(line.p[0])+[0.,0.,1.5]
        facing=line.heading(0.,2.)
        for _ in range(4):
            t,im=cam.get()
            for z in (0.,.16,-.12):
                bike=Rider(scene,expected-.16*bearing(facing)+[0.,0.,z],facing)
                bike.strips=sa_strip_ncc
                if not bike.update(im,t-origin,set(),cam.observed):continue
                ref=bike.eye.copy()
                if 'strip' not in bike.last and (bike.last['inliers']<55 or bike.last['ratio']<=.68):continue
                u,second=cam.get()
                if bike.update(second,u-origin,set(),cam.observed)and np.linalg.norm(ref-bike.eye)<.08:break
                t,im=cam.get()
            else:bike=None
            if bike is not None:break
            from Field.sa_parking import stopped
            bike=stopped(cam,scene,origin,line.p[0],facing)
            if bike is not None:break
        else:raise RuntimeError('No visual confirmation of park position')
        bike.strips=sa_strip_ncc
        rows=[];changes=[];first=bike.last
        if evidence:
            # One rolling window, serialized only after the control loop is over.
            from collections import deque
            ring=deque(maxlen=32)
            update=cam.get
            def measured():
                stamp,im=update()
                if bike.fail<5:ring.append((stamp-origin,cam.observed[0]))
                return stamp,im
            cam.get=measured
        reason=command(page,cam,bike,line,tag,rows,origin,changes,metres/3.5+22.)
        page.wait_for_timeout(525)
        data=dict(name=tag,source=source,start=start,path=line.p,hour=hour,weather=weather,keys=changes,
            rows=rows,first=first,reason=reason,**obs.export(origin))
        for sample in [first,*rows]:
            for key,value in sample.items():
                if isinstance(value,np.generic):sample[key]=value.item()
        write(NATIVE/f'{tag}.json',data)
    if evidence:
        np.savez(NATIVE/f'{tag}-buffer.npz',times=np.array([t for t,im in ring]),
            **{f'v{j}':cv2.imencode('.png',im,[cv2.IMWRITE_PNG_COMPRESSION,1])[1]for j,(t,im)in enumerate(ring)})
    s=np.asarray([u for u in data['skeleton']if u[0]>=0])
    a=s[:,2:4];progress=0.;cross=[]
    for pos in a:
        offset,q,_=line.project(pos,near=progress,back=2.,ahead=3.5)
        progress=max(q,progress);cross.append(offset)
    out=dict(tag=tag,source=source,start=start,planned=scale(line.total),reason=reason,
        seated=bool((s[:,11]==1).all()),metres=scale(np.linalg.norm(np.diff(a,axis=0),axis=1).sum()),
        end=scale(xy(a[-1],line.p[-1])),furthest=scale(progress),crossTrack=stats(cross),hour=hour,weather=weather,
        visual=evaluate(rows,s),strips=sum('strip'in r for r in rows),recoveries=sum('recovered'in r for r in rows),
        scope='Known parking site, timed keys and camera only. No global localization, mounting or dismounting credit.')
    save('sa-'+tag,out);print('shuttle',out,flush=True)
    return out

if __name__=='__main__':
    cv2.setNumThreads(1)
    if sys.argv[1]=='capture':capture(sys.argv[2],sys.argv[3],float(sys.argv[4]),float(sys.argv[5]),*[float(x)if i==2 else int(x)for i,x in enumerate(sys.argv[6:])])
    elif sys.argv[1]=='replay':replay_sample(sys.argv[2])
    elif sys.argv[1]=='loop':loop(sys.argv[2],sys.argv[3],float(sys.argv[4]),float(sys.argv[5]),*[int(x)for x in sys.argv[6:]])
    else:raise ValueError(sys.argv[1])
