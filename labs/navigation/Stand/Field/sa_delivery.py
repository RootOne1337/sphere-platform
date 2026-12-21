"""Invoke the physical lab using coordinate commands. Fixture construction is separate from route solving."""
from Field.sa_transfers import *
from Field.sa_bike import evaluate
from Field.sa_dispatch import dispatch,road_index
from Field.sa_solids import volumes
from Field.sa_corridor import ahead,select as select_region
from concurrent.futures import ThreadPoolExecutor
from Field.sa_wide import select_lens,WideCamera
from Field.sa_axis import inspect as inspect_axis
from contextlib import contextmanager,nullcontext

# An inventory and two fixed pickup districts, available to all trials irrespective of the selected fixture.
STANDS=[[-1371.,2525.,8.75],[-2902.,2511.,8.625]]
# The engine only needs initial player, bike and their orientations. The old dummy course
# used to declare them is never passed as a controller input.
SETUPS={'city':('outer-city',14.,176.),'west':('outer-long',18.,198.)}
TASKS={
    'city':dict(via=[[-1351.23,2555.90,8.5],[-1351.42,2604.92,8.5],[-1342.70,2649.85,8.5]],goal=[-1332.9,2707.95,8.70]),
    'west':dict(via=[[-2903.04,2557.04,8.375],[-2900.77,2607.15,8.375],[-2898.59,2652.86,8.375]],goal=[-2863.34,2717.27,8.625]),
}
def pickup(name):
    dummy,_,_=route_with_parking(*SETUPS[name])
    return dummy

def ordered(s,marks):
    from Field.sa_waypoints import visits
    return visits(s,marks)

def score_mission(name):
    data=read(NATIVE/f'{name}.json')
    result=grade_transfer(data)
    steps=np.asarray([u for u in data['skeleton']if u[0]>=0.])
    riding=steps[steps[:,11]>0.]
    visits=ordered(riding,data['requested'][:-1])
    first=next((k[0]for k in data['keys']if k[1]=='w'and k[2]),None)
    result.update(visits=visits,requested=data['requested'],trace=digest(NATIVE/f'{name}.json'),
        seed=data['seed'],commandToMove=scale(data['seed']['prepared']+first)if first is not None else None)
    result['recoveries']=[q['recovered']for q in data['rows']if 'recovered'in q]
    if data['seed'].get('roadTexture'):
        used=[q for q in data['rows']if 'strip'in q]
        result['roadTexture']=dict(frames=len(used),total=len(data['rows']),
            positions=evaluate(used,steps)if len(used)>1 else None,
            scope='Short tracking corrections only. Repeated patterns cannot confirm an absolute pose.')
    if data['video']:result['video']=film(NATIVE/f'{name}.webm')
    if len(riding)>20 and 'transition'in data:
        result['audit']=inspect_axis(name,expected=result['trace'])
        if result['audit']['centrePaint']['overlap']>0:result['arrived']=False
    if len(visits)!=len(data['requested'])-1:result['arrived']=False
    save('sa-'+name,result)
    print('delivery',name,result['arrived'],data['reason'],len(visits),result['bike'].get('travel'),
          result.get('departure',{}).get('finish'),result['commandToMove'],flush=True)
    return result

def road_plan(roads,nav,surface,origin,vehicles,goals):
    if hasattr(roads,'solve'):
        path,line,meta=roads.solve(nav,surface,origin.tolist(),vehicles,goals)
        from Field.sa_clearance import inspected
        from Field.sa_relax import fallback as checked
        from Field.sa_buffer import improve
        inspected(roads,line,meta)
        line=checked(roads,line,meta,goals[:-1])
        line=improve(roads,line,meta,goals[:-1])
        path['legs'][1].update(path=line.p,length=line.total)
    else:path,line,meta=dispatch(nav,surface,roads,origin.tolist(),vehicles,goals)
    return path,line,meta

def prepare_command(page,cam,bank,name,roads,nav,surface,vehicles,goals,*,automatic=False):
    cam.get();tick=time.perf_counter()
    with ThreadPoolExecutor(max_workers=1)as loader:
        def start_loader():
            nonlocal pending
            if not hasattr(bank,'scene'):pending=loader.submit(ahead,roads,vehicles,goals)
        pending=None
        found=locate(bank,page,cam,name,after_capture=start_loader)
        if not found:raise ValueError('Unconfirmed starting location')
        foot,_,seed=found
        origin=foot.pos.copy()
        origin[2]-=1.56
        def scooter():return road_plan(roads,nav,surface,origin,vehicles,goals)
        if automatic:
            from Field.sa_choice import choose
            from Field.sa_walk_plan import solve
            def walk():return solve(nav,surface,origin.tolist(),goals,scene=bank.scene)
            (path,line,meta),seed['choice']=choose(origin.tolist(),goals,vehicles,walk,scooter)
        else:path,line,meta=scooter()
        if hasattr(bank,'scene'):
            if foot.scene is not bank.scene:raise ValueError('Different map references')
            foot.scene.corridor=dict(prefetched=False,wait=0.,reuse='resident world')
        else:foot.scene=select_region(pending,path)
    meta.update(window=foot.scene.corridor)
    seed['prepared']=scale(time.perf_counter()-tick)
    if meta.get('mode')=='walk':
        return foot,line,path,meta,seed
    print('chosen',meta['road'],meta['vehicleIndex'],meta['drop'],'ready',seed['prepared'],flush=True)
    return foot,line,path,meta,seed


def live_command(page,cam,name,vehicles,goals,video,prepared):
    foot,line,path,meta,seed=prepared
    data,clock=traverse(page,cam,foot,line,path,name,video)
    data.update(name=name,label=meta['road'],start=meta['start'],path=line.p,seed=seed,goal=path['end'],meta=meta,
                video=video,requested=goals,inventory=vehicles)
    return data,clock

@contextmanager
def navigation(*,world=True,network=True,metre=True,fast=True,crossings=True,split=True,adaptive=True,compact=True):
    """Reusable resources only. A navigation session carries no player state."""
    from Field.sa_roads import Streets,road_nav
    volumes()
    if compact:
        from Field.sa_compact import Compact,warm
        bank=Compact()
        try:warm(bank)
        except BaseException:
            bank.close()
            raise
    else:bank=visual_bank(not world,1,None if world else np.vstack([fixtures(),STANDS]),metre=metre,split=split,adaptive=adaptive)
    if fast and not compact:
        from Field.sa_fast import search
        bank.locate=lambda sw:search(bank,sw)
    import contextlib
    life=contextlib.closing(bank)if hasattr(bank,'close')else contextlib.nullcontext()
    with life,road_nav()as mesh,walking_mesh()as nav,pavement(nav)as surface:
        if crossings:
            from Field.sa_corridors import NetworkAlternatives
            roads=NetworkAlternatives(mesh)
        else:roads=Streets(mesh)if network else road_index()
        if network:
            from Field.sa_checks import prime
            prime(roads.mesh)
        yield bank,roads,nav,surface


def delivery(name,zone,goals,hour,weather,video=False,world=False,network=False,metre=False,fast=False,crossings=False,damped=False,strips=False,split=False,adaptive=False,compact=False,*,resources=None,prepare_only=False,paced=False,exterior=False,automatic=False,flow=False):
    if flow and not strips:raise ValueError('Motion prediction requires road texture tracking')
    if automatic and not (compact and crossings and exterior):raise ValueError('Automatic travel requires exterior routing with a resident map')
    if paced:damped=True
    if compact:
        if not (world and network):raise ValueError('Single map requires the road network')
        adaptive=True
    if adaptive:split=metre=fast=True
    if crossings and not network:raise ValueError('Bridges require the road network')
    if fast and not metre:raise ValueError('Fast scheduling requires the metre index')
    if network and not world:raise ValueError('Dynamic routing requires the global visual map')
    if not re.fullmatch('[a-z0-9-]+',name)or any((NATIVE/f'{name}{z}').exists()for z in ('.json','.webm','-reject.json')):raise ValueError(name)
    if isinstance(zone,int)and network:
        from Field.sa_kerbs import fixture,inputs
        stocks={zone:fixture(zone)}
        _,positions,configured=inputs(zone)
        if not goals:goals=configured
    elif zone in SETUPS:
        stocks={k:pickup(k)for k in SETUPS}
        positions=[d['vehicle']for d in stocks.values()]
    else:raise ValueError(zone)
    setup=preset()[0]
    setup.update(scenario('delivery',stocks[zone],hour,weather,traffic_test=True)[0])
    # Dispose of all fixture paths and labels before the first image is captured.
    del stocks
    if resources is not None and not (compact and crossings):
        raise ValueError('Reusable services require compact and crossings')
    session=nullcontext(resources)if resources is not None else navigation(
        world=world,network=network,metre=metre,fast=fast,crossings=crossings,split=split,adaptive=adaptive,compact=compact)
    obs=Observer()
    with session as (bank,roads,nav,surface),run('range',overlay=setup,observe=obs,bone=True,materials=Ground(),surface=exterior)as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(720)
        select_lens(page,1);cam=WideCamera(page,1,sensor=flow)
        if paced:
            from Field.sa_paced import Paced
            cam.damping=Paced()
        elif damped:
            from Field.sa_damped import Damp
            cam.damping=Damp()
        if strips:
            if flow:from Field import sa_approach as sa_strip_ncc
            else:from Field import sa_strip_ncc
            sa_strip_ncc.preload()
            cam.strips=sa_strip_ncc
        if prepare_only and video:raise ValueError('Preview cannot record a trip')
        capture_setup=None
        if video:
            from Field.sa_capture_ready import prepare as prepare_capture
            capture_setup=prepare_capture(page)
        origin_time=time.perf_counter()
        ready=prepare_command(page,cam,bank,name,roads,nav,surface,positions,goals,automatic=automatic)
        foot,line,path,meta,seed=ready
        if meta.get('mode')=='walk':
            from Field.sa_walk_command import follow_walk
            return follow_walk(page,cam,foot,bank,nav,surface,obs,name,hour,weather,video,goals,path['start'],
                               line,path['marks'],meta['footpath'],seed,origin_time,prepare_only,capture_setup,{})
        if prepare_only:
            seconds=scale(time.perf_counter()-origin_time)
            if exterior:seed['exterior']=digest(SOURCE/'sa_water_scope.py')
            # Camera-only result is frozen before reading the observer.
            if not obs.skeleton:raise ValueError('No independent pose')
            truth=obs.skeleton[-1]
            return dict(name=name,seed=seed,wall=seconds,planned=scale(line.total),stops=len(goals)-1,
                        error=scale(xy(truth[2:4],path['start'])),requested=goals,approach=meta['approach'],
                        departure=meta['departure'],safety=meta['clearance'])
        data,clock=live_command(page,cam,name,positions,goals,video,ready)
        if exterior:data['seed']['exterior']=digest(SOURCE/'sa_water_scope.py')
        if flow:data['seed'].update(flow={key:digest(SOURCE/key) for key in ('sa_bike.py','sa_road_flow.py','sa_turn_flow.py','sa_approach.py','sa_lights.py','sa_ride.py','sa_capture_clock.py','sa_sensor.py','sa_pilot.py','sa_wide.py','sa_visibility_speed.py','sa_brake_bands.py','sa_strip_ncc.py','sa_road_witness.py','sa_road_joint.py','sa_road_shapes.py','sa_normals.py','sa_recover.py','sa_parking.py','sa_transfers.py','sa_foot_witness.py')})
        if video:data['seed'].update(captureSetup=capture_setup)
        if damped:data['seed'].update(response=cam.damping.sha)
        if paced:data['seed'].update(paced=digest(SOURCE/'sa_paced.py'))
        data['seed'].update(metre=metre,parallel=fast,roadTexture=strips,correctedRows=bank.metre.rebound if split else 0)
        if compact:data['seed'].update(singleMap=bank.load)
        if adaptive:
            from Field.sa_adaptive import WEIGHTS
            data['seed'].update(calibration=WEIGHTS,gpu=bank.deviceBytes)
        data.update(status=status(page),**obs.export(clock))
        for sequence in (data['rows'],data['foot'],data['tail']):
            for item in sequence:
                for k,v in item.items():
                    if isinstance(v,np.generic):item[k]=v.item()
        write(NATIVE/(name+'.json'),data)
    return score_mission(name)

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('name')
    parser.add_argument('zone',choices=SETUPS,nargs='?')
    parser.add_argument('--site',type=int)
    parser.add_argument('--checkins',action='store_true')
    parser.add_argument('--go',nargs=3,action='append',type=float,metavar=('X','Y','Z'))
    parser.add_argument('--hour',type=int,default=12)
    parser.add_argument('--weather',type=int,default=1)
    parser.add_argument('--world',action='store_true')
    parser.add_argument('--video',action='store_true')
    parser.add_argument('--network',action='store_true')
    parser.add_argument('--crossings',action='store_true')
    parser.add_argument('--damped',action='store_true')
    parser.add_argument('--paced',action='store_true')
    parser.add_argument('--exterior',action='store_true',help='Use matched outdoor water profile in the offline session')
    parser.add_argument('--strips',action='store_true')
    parser.add_argument('--compact',action='store_true',help='Use a single resident map and calibrated fixed-patch verification')
    parser.add_argument('--adaptive',action='store_true',help='Use camera calibration, angular contours and corrected metre reference')
    parser.add_argument('--split',action='store_true')
    parser.add_argument('--metre',action='store_true')
    parser.add_argument('--fast',action='store_true')
    opt=parser.parse_args()
    if (opt.strips or opt.split or opt.adaptive or opt.compact)and opt.site is None:parser.error('Select a surveyed site for calibrated or texture trials')
    if (opt.crossings or opt.damped or opt.paced or opt.exterior)and opt.site is None:parser.error('Select a surveyed site for --crossings or --damped')
    if opt.checkins:
        if opt.site is None or opt.go:raise ValueError('Select a single registered command')
        from Field.sa_multistop import command
        opt.go=command(opt.site,bridges=opt.crossings)
    if not re.fullmatch('[a-z0-9-]+',opt.name):raise ValueError('Invalid trial id')
    if opt.site is not None:
        if opt.zone:raise ValueError('Select one fixture')
        delivery(opt.name,opt.site,opt.go,opt.hour,opt.weather,opt.video,True,True,opt.metre,opt.fast,opt.crossings,opt.damped,opt.strips,opt.split,opt.adaptive,opt.compact,paced=opt.paced,exterior=opt.exterior)
    elif not opt.zone:score_mission(opt.name)
    else:
        task=TASKS[opt.zone]
        delivery(opt.name,opt.zone,opt.go or [*task['via'],task['goal']],opt.hour,opt.weather,opt.video,opt.world or opt.network or opt.metre,opt.network,opt.metre,opt.fast)
