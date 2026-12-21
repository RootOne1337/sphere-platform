"""Course start, rotation, global search, independent waypoints, visual steering and post-run evaluation."""
from Field.sa_sweep import *
from Field.sa_pilot import control,status
from Field.sa_vision import sensor_gray,bearing
from Field.sa_store import Live as World
from Field.stereo import locate_sweep_3d
from Field.tracker import Tracker
from Field.refine import refine
from Field.rings import Hit
from Field.neighborhood_walk import walking_mesh,pavement,network,HeightTiles,repair
from Field.arc import Arc
from Field.footprint import verified
from Field.detour import splice
import copy
from Field.sa_eval import assess
import re
def getroute(code):
 from Field.arc import Arc
 f=RUNS/(code+'.npz')
 path=plain(np.load(f)['path'])
 a=Arc(path)
 ride=[path[-1],a.at(a.total-10.)];off=[ride[-1],a.at(a.total-16.)]
 r=read(SOURCE_GAME/'sphere-route.json')
 paths=[path,ride,off]
 r.update(start=path[0],vehicle=path[-1],end=off[-1])
 for leg,line in zip(r['legs'],paths):leg.update(path=line,length=length(line))
 return r
cases={'town':('block-1-10',12,1),'outskirts':('block-14-4',22,8),'central':('block-2-6',8,9),'rural':('block-22-3',13,1),'north':('block-18-10',18,4),'center4':('block-4-5',7,1)}

class Trip:
    """The controller gets a map, visual measurements and destination coordinates, no simulator state."""
    def __init__(self,line,scene,pose,marks,name):
        self.map=Tracker(pose,scene)
        self.map.profile=line;self.marks=marks;self.mark=0
        self.snapshot=0;self.next=0.;self.name=name
        self.rolls=[]
    def update(self,v,s,xte,im):
        self.map.metres=s
        self.map.refresh(v.eye)
        v.scene=self.map.scene
        if self.mark<len(self.marks) and s+.7>=self.marks[self.mark]:
            print('checkpoint',self.mark+1,scale(s),scale(xte),flush=True);self.mark+=1
        if s>=self.next:
            p=NATIVE/f'{self.name}-check-{self.snapshot%4}.jpg'
            cv2.imwrite(str(p),im,[cv2.IMWRITE_JPEG_QUALITY,90])
            self.snapshot+=1;self.next=s+112.
    def look(self,page,cam,v,expected=0.):
        # If one facade is blank, use another independent sweep while stationary.
        tic=time.perf_counter()
        frames,stamps,t=photograph(page,cam)
        try:sweep,proof=prepare(frames,stamps)
        except ValueError as ex:
            print('recheck declined',str(ex)[:155],flush=True)
            return
        best=None
        for shift,turn in ((expected,0.),(0.,0.),(.5*expected,0.),(expected,-.17),(expected,.17),(0.,-.37),(0.,.37)):
            h=Hit(0,(v.eye+shift*bearing(v.yaw)).tolist(),angle(v.yaw+turn),0.)
            test=refine(v.scene,h,sweep.images,sweep.angles,sweep.pitch,maxiter=4)
            last=test['checks'][-1]
            if not last or not last['accepted']or last['inliers']<220 or last['ratio']<.68 or last['views']<3 or last['residual']>.60:continue
            if np.linalg.norm(last['shift'][:3])>.1 or math.dist(test['eye'],v.eye)>2.25:continue
            best=test;break
        if best is None:
            print('weak multiview',scale(self.map.metres),proof['coverageGap'],flush=True)
            return
        v.eye=np.array(best['eye']);v.yaw=best['heading'];v.pitch=best['pitch'];v.prev=sensor_gray(cam.get()[1]);v.fails=0
        elapsed=scale(time.perf_counter()-tic)
        self.rolls.append(dict(time=elapsed,metres=scale(self.map.metres),points=last['inliers']))
        print('sweep relock',self.rolls[-1],flush=True)
        return elapsed
    def close(self):
        self.map.close()
        return dict(refreshed=self.map.rebuild,cacheWait=stats(self.map.cache_wait),rolls=self.rolls)

def locate(bank,page,cam,name,*,after_capture=None):
    start=time.perf_counter()
    frames,stamps,t=photograph(page,cam.raw if hasattr(cam,'raw')else cam)
    if after_capture is not None:after_capture()
    def rejected(reason):
        out=NATIVE/(name+'-ring.npz')
        np.savez(out,times=stamps,**{f'v{j}':cv2.imencode('.png',im,[cv2.IMWRITE_PNG_COMPRESSION,1])[1]for j,im in enumerate(frames)})
        write(NATIVE/(name+'-reject.json'),dict(seconds=t,total=scale(time.perf_counter()-start),response=reason,source=digest(out)))
        print('Rejected before movement',str(reason)[:120],flush=True)
        return None
    try:
        if hasattr(cam,'profile'):
            from Field.sa_wide import raw_sweep
            sweep,proof=raw_sweep(frames,stamps,cam.profile)
        else:sweep,proof=prepare(frames,stamps)
    except ValueError as ex:return rejected(dict(calibration=str(ex)))
    before=time.perf_counter()
    if hasattr(bank,'locate'):
        pose,scene,res=bank.locate(sweep)
        indexed=len(bank.eyes)
    else:
        pose,scene,res=locate_sweep_3d(bank,sweep,budget=max(1.,9.85-(before-start)),early=False)
        indexed=len(bank.map.eyes)
    total=scale(time.perf_counter()-start)
    print('first fix',t,proof['prepared'],total,pose,flush=True)
    if not pose:return rejected(dict(preparation=proof,search=res))
    final=res['attempts'][-1]['test']['checks'][-1]
    if final['ratio']<.86 or final['residual']>.4:return rejected(dict(preparation=proof,weak=final))
    seed=dict(pose=[*pose['eye'],pose['heading'],pose['pitch']],load=bank.init,fromFirstFrame=total,
              inliers=final['inliers'],landmarks=indexed,mode='catalogue' if hasattr(bank,'places')else 'world',places=getattr(bank,'places',0),scan=t,calibration=proof,ratio=final['ratio'],
              residual=final['residual'],candidates=len(res['attempts']))
    # A wide input is reprojected to the reference lens only inside the tracker.
    opt=getattr(cam,'profile',0)
    seed['optics']=opt
    v=Vision(scene,pose['eye'],pose['heading'],PITCH if opt else pose['pitch'])
    _,im=cam.get();v.prev=sensor_gray(im)
    return v,pose,seed

def prepared_graph(graph):
    # Independent of the actual start, commands and first-person images.
    tic=time.perf_counter()
    solid=copy.copy(graph)
    result=verified(solid)
    return graph,solid,result,scale(time.perf_counter()-tic)

def plan(nav,surface,graphs,goals,start):
    tic=time.perf_counter()
    request=[start,*goals]
    tiles=HeightTiles()
    graph,solid,mask,delay=graphs
    try:preferred=solid.plan(request)
    except ValueError:preferred=graph.plan(request)
    arc,marks,details=splice(nav,surface,*preferred,solid,tiles=tiles)
    from Field.sa_solids import volumes
    volumes().require(arc.samples(.85))
    if any(xy(arc.at(s),point)>1.1 for point,s in zip(request,marks)):raise ValueError('Waypoint changed')
    return arc,marks,dict(time=scale(time.perf_counter()-tic),length=scale(arc.total),read=tiles.hits,new=tiles.loads,marks=marks,support=delay,detours=len(details['repairs']))

def visual_bank(shortlist,optics,points=None,*,metre=False,split=False,adaptive=False):
    if adaptive and not split:raise ValueError('Camera calibration requires the corrected reference')
    if split and not metre:raise ValueError('Material corrections require the metre index')
    if metre:
        if shortlist or optics!=1 or points is not None:raise ValueError('Metre search requires wide optics and no place list')
        from Field.sa_metre_pose import AllWeather,warm
        if adaptive:
            from Field.sa_adaptive import Adaptive
            bank=Adaptive()
        else:bank=AllWeather(split=split)
        try:warm(bank)
        except BaseException:
            bank.close()
            raise
        return bank
    if not shortlist:
        if optics==1:
            from Field.sa_warm import Global,prime
            bank=Global()
            try:prime(bank)
            except BaseException:
                bank.close()
                raise
            return bank
        return World()
    if optics==1:
        from Field.sa_geometry import VerifiedCells
        return VerifiedCells(points)
    from Field.sa_places import Places,fixtures
    return Places(fixtures()if points is None else np.asarray(points))

def trip(name,location,limit=1200,shortlist=False,optics=0):
    if not re.fullmatch('[a-z0-9-]+',name):raise ValueError(name)
    if any((NATIVE/(name+q)).exists()for q in ('.json','-reject.json')):raise FileExistsError(name)
    code,h,w=cases[location]
    fixture=getroute(code)
    setup=read(RUNS/(code+'.json'))
    goals=setup['request'][1:]
    o,a=preset()
    inputs,mission=scenario('sweep',fixture,h,w,traffic_test=True)
    o.update(inputs)
    t=time.perf_counter()
    ground=Ground()
    bank=visual_bank(shortlist,optics)
    obs=Observer()
    with walking_mesh()as nav,pavement(nav)as surface:
        # Prepare destination district geometry only. The visual search never gets the district.
        graph,cache=network(nav,surface,setup['design']['center'])
        graphs=prepared_graph(graph)
        prepared=scale(time.perf_counter()-t)
        print('map and goal network',prepared,cache,flush=True)
        with run('range',overlay=o,observe=obs,bone=True,materials=ground)as page:
            page.keyboard.press('F8',delay=78);page.wait_for_timeout(700)
            if optics:
                from Field.sa_wide import WideCamera,select_lens
                select_lens(page,optics)
                cam=WideCamera(page,optics)
            else:cam=Camera(page)
            cam.get();start=time.perf_counter()
            measurement=locate(bank,page,cam,name)
            if measurement is None:raise ValueError('Unconfirmed world start')
            v,pose,seed=measurement
            start_point=v.pos.copy();start_point[2]-=1.56
            line,marks,pathdata=plan(nav,surface,graphs,goals,start_point.tolist())
            pathdata['ready']=scale(time.perf_counter()-start)
            print('route',pathdata,flush=True)
            service=Trip(line,v.scene,pose,marks[1:],name)
            rows=[];changes=[];reason='failure';origin=time.perf_counter()
            try:
                reason=control(page,cam,v,line.p,limit,origin,changes,rows,None,service)
                page.wait_for_timeout(610)
            finally:out=service.close()
            elapsed=scale(time.perf_counter()-origin)
            data=dict(reason=reason,elapsed=elapsed,mission=mission,light=[h,w],seed=seed,keys=changes,terrain=ground.report,
                    path=line.p,goals=goals,plan=pathdata,prepare=prepared,tracker=out,rows=rows,status=status(page),
                    **obs.export(origin))
            write(NATIVE/(name+'.json'),data)
    report=score(data)
    report['trace']=digest(NATIVE/(name+'.json'))
    save('sa-'+name,report)
    print('finish',name,reason,report['travelMetres'],report['goalDistance'],report['visited'],report['trackError'],flush=True)
    return report

def score(data):
    report=assess(data)
    s=np.array([r for r in data['skeleton']if r[0]>=0])
    xytrace=s[:,2:4]
    goaldata=[]
    cursor=0
    for goal in data['goals']:
        d=np.linalg.norm(xytrace[cursor:]-goal[:2],axis=1)
        if not len(d)or d.min()>1.6:break
        first=int(np.flatnonzero(d<=1.6)[0])
        later=np.flatnonzero(d[first:]>1.6)
        end=first+int(later[0]) if len(later) else len(d)
        j=first+int(np.argmin(d[first:end]))
        goaldata.append(dict(error=scale(d[j]),seconds=scale(s[cursor+j,0])))
        cursor+=end
    health=np.array([q[6]for q in data['body']if q[0]>=0])
    first=next((k[0]for k in data['keys']if k[1]=='w'and k[2]),None)
    report.update(firstKey=scale(data['plan']['ready']+first)if first is not None else None,
           courseOnly=data.get('mission',{}).get('courseOnly',False),health=[float(health[0]),float(health.min())],visited=len(goaldata),requested=len(data['goals']),goals=goaldata,plan=data['plan'],
           tracker=data['tracker'],start=data['seed'],startup=data['prepare'])
    samples=[r for r in data.get('conditions',[])if r[0]>=0]
    if samples:
        report['weather']=dict(begin=samples[0],end=samples[-1],clockSamples=len(samples),
              codes=sorted({tuple(row[4:])for row in samples}))
    report['arrived']=bool(report['arrived'] and health.min()>0 and len(goaldata)==len(data['goals']))
    return report
if __name__=='__main__':trip(sys.argv[1],sys.argv[2],float(sys.argv[3])if len(sys.argv)>3 else 1200,'--places'in sys.argv,1 if '--wide'in sys.argv else 0)
