"""Short fault reproduction at a surveyed point. This is not a blind start."""
from Field.sa_long import *
from Field.stereo import partial_scene
from Field.sa_sweep import PITCH

def test_failure():
    case=read(NATIVE/'journey-e.json')
    shot=HOME/'reports/bridge-loss.png'
    last=next(x for x in reversed(case['rows'])if x['accepted'])
    image=cv2.imread(str(shot))
    p=np.asarray(last['pose'][:3]);yaw,tilt=last['pose'][3:]
    scene=partial_scene(p);eye=p+bearing(yaw)*.21
    end=next(t for t,k,down in case['keys']if k=='w'and not down and t>last['t'])
    expected=1.56*(end-last['t']+.105)
    rows=[]
    for gap in [0.,.6,expected,expected+.25,expected-.14]:
        v=Vision(scene,eye.copy(),yaw,tilt)
        ok=v.local_step(image,gap)
        rows.append(dict(input=scale(gap),ok=ok,estimated=v.eye.tolist(),update=v.last))
    truth=case['skeleton'][-1][13:16]
    for r in rows:r.update(error=scale(xy(r['estimated'],truth))if r['ok']else None)
    if any(r['ok']for r in rows[:2])or not rows[2]['ok']or rows[2]['error']>.15:raise ValueError(rows)
    save('sa-bridge-replay',dict(expected=scale(expected),shot=digest(shot),results=rows,limit='Local re-acquisition only. One frame and a previous measured position.'))
    print([(a['input'],a['error'])for a in rows])

def contrast():
    from Field.sa_vision import alignment
    runs=[]
    for name,png,step in [('journey-e','bridge-loss',1.40),('bridge-a','bridge-final',3.0)]:
        data=read(NATIVE/f'{name}.json')
        im=HOME/f'reports/{png}.png';image=cv2.imread(str(im))
        last=next(x for x in reversed(data['rows'])if x['accepted'])
        xyz=np.asarray(last['pose'][:3]);h,t=last['pose'][3:]
        scene=partial_scene(xyz);pairs=[]
        for w in [224,288,320]:
            eye=xyz+bearing(h)*(.21+step)
            tests=[alignment(scene,image,eye,h,t,w,compensate=b)for b in (False,True)]
            if not all(tests)or tests[1]['inliers']<=tests[0]['inliers']or tests[1]['ratio']<.7:raise ValueError(tests)
            pairs.append(dict(width=w,original=tests[0],lifted=tests[1]))
        runs.append(dict(id=name,source=digest(im),offset=step,comparison=pairs))
    save('sa-bridge-dark',dict(cases=runs,scope='Two known offsets near the stopped camera. Paired feature count test, not a relocalization trial.'))

def turn(name='bridge-b',frame='bridge-yaw',label_out='sa-bridge-turn'):
    p=read(NATIVE/f'{name}.json')
    shot=HOME/f'reports/{frame}.png'
    last=next(x for x in reversed(p['rows'])if x['accepted'])
    image=cv2.imread(str(shot))
    xyz=np.array(last['pose'][:3]);h,t=last['pose'][3:]
    scene=partial_scene(xyz)
    end=next(k[0]for k in p['keys']if k[0]>last['t']and k[1]=='w'and not k[2])
    expected=1.56*(end-last['t']+.105)
    rows=[]
    for label,im in [('frame',image),('blank',np.full_like(image,24)),('elsewhere',cv2.imread(str(HOME/'reports/bridge-loss.png')))]:
        v=Vision(scene,xyz+.21*bearing(h),h,t)
        sign=next((1 if key=='a'else -1 for ti,key,on in reversed(p['keys'])if key in ('a','d') and ti>last['t']-.62),0)
        ok=v.after_turn(im,expected,sign)
        rows.append(dict(input=label,accepted=ok,estimated=v.eye.tolist(),angle=v.yaw,diagnostic=v.last))
    stand=p['skeleton'][-1]
    err=scale(xy(rows[0]['estimated'],stand[13:16]))
    rot=scale(math.degrees(abs(angle(rows[0]['angle']-stand[9]))))
    if not rows[0]['accepted'] or err>.12 or rot>.5 or any(row['accepted']for row in rows[1:]):raise ValueError((err,rot,rows))
    save(label_out,dict(lastApproach=scale(expected),shot=digest(shot),results=rows,metres=err,degrees=rot))
    print('turn replay',err,rot,rows[0]['diagnostic'],flush=True)

def run_part(name,source='journey-e',offset=1219.,hour=21,weather=9):
    if (NATIVE/(name+'.json')).exists():raise FileExistsError(name)
    p=read(NATIVE/(source+'.json'))
    full=Arc(p['path']);path=[full.at(offset)]+[a for a,s in zip(full.p,full.s)if s>offset+.26]
    line=Arc(path)
    route=getroute(cases['central'][0]);route.update(start=path[0])
    route['legs'][0].update(path=line.p,length=line.total)
    obs=Observer();o,_=preset()
    o.update(scenario('bridge',route,hour,weather,traffic_test=True)[0])
    scene=partial_scene(path[0])
    with run('range',overlay=o,observe=obs,bone=True,materials=Ground())as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(720)
        cam=Camera(page)
        _,im=cam.get()
        t=path[0];yaw=longitude(t,path[1])
        v=Vision(scene,np.array(t)+[0.,0.,1.54]+.21*bearing(yaw),yaw,PITCH)
        v.prev=sensor_gray(im)
        fix=dict(eye=v.eye.tolist(),heading=yaw,pitch=PITCH)
        seed=dict(pose=[*v.eye,yaw,PITCH],fromFirstFrame=None,load=None,mode='diagnostic',inliers=0,landmarks=0)
        service=Trip(line,scene,fix,[line.total],name)
        keys=[];rows=[];origin=time.perf_counter()
        try:
            state=control(page,cam,v,path,line.total/1.2+32.,origin,keys,rows,None,service)
            page.wait_for_timeout(510)
        finally:out=service.close()
        data=dict(reason=state,elapsed=scale(time.perf_counter()-origin),light=[hour,weather],
             seed=seed,keys=keys,path=path,goals=[path[-1]],tracker=out,rows=rows,status=status(page),
             mission=dict(courseOnly=True),plan=dict(ready=0.,time=None),prepare=None,**obs.export(origin))
        write(NATIVE/(name+'.json'),data)
    if not any(r['accepted']for r in rows):print('start failure',flush=True);return
    rep=score(data)
    rep.update(conditions=data['conditions'],sampledStart=True)
    save('sa-'+name,rep)
    print(state,rep['goalDistance'],rep['travelMetres'],rep['trackError'],rep['recoveries'],rep['starts'],flush=True)

if __name__=='__main__':
    if len(sys.argv)>1:run_part(sys.argv[1])
    else:test_failure();contrast();turn()
