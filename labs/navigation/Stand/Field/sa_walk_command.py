"""Walk to ordered XYZ destinations after an independent 360-degree start."""
from Field import *
from Field.sa_long import Trip,locate,control,score
from Field.sa_delivery import (run,Observer,preset,scenario,SOURCE_GAME,Ground,status,
    WideCamera,select_lens,NATIVE,film,bearing)
from Field.sa_trial import record
from Field.sa_walk_plan import solve,visits,complete
from Field.sa_pavement import check
from types import SimpleNamespace
import re

class WalkFeedback:
    """The entire static map is resident. No position from the test engine is available."""
    look=Trip.look
    @staticmethod
    def lookahead(aim,xte):
        # A parallel offset of 0.38 m creates only 7.5 degrees of error
        # at 2.9 m. Steer into the verified strip before going straight.
        return min(aim,2.9-1.54*max(0.,min(1.,(xte-.12)/.15)))
    def __init__(self,line,marks):
        self.map=SimpleNamespace(metres=0.)
        self.marks=marks
        self.rolls=[]
        self.mark=0
    def update(self,vision,s,xte,image):
        self.map.metres=s
        if self.mark<len(self.marks)and s+.7>=self.marks[self.mark]:
            self.mark+=1
            print('checkpoint',self.mark,scale(s),scale(xte),flush=True)
    def summary(self):
        return dict(refreshed=0,rolls=self.rolls,localRebuild=False)

def setup_exterior(spawn,hour,weather):
    point=spawn[:3];direction=math.radians(spawn[3])
    fixture=read(SOURCE_GAME/'sphere-route.json')
    front=(np.asarray(point)+.4*bearing(direction)).tolist()
    fixture['start']=point
    first=fixture['legs'][0]
    first['path']=[point,front,fixture['vehicle']]
    first['length']=length(first['path'])
    config=preset()[0]
    overrides,info=scenario('walk',fixture,hour,weather,traffic_test=True)
    config.update(overrides)
    return config,info

def assess_walk(name,data,surface):
    out=score(data)
    samples=np.asarray([r for r in data['skeleton']if r[0]>=0])
    measured=visits(samples,data['goals'])
    actual=bool(complete(samples,data['goals'],measured) and data['reason']=='arrived' and
        out['health'][1]>0 and data['status'][0]==9 and not data['status'][4])
    floor=check(surface,samples)if out['travelMetres']>=.31 else None
    pavement=bool(floor and floor['gapLength']==0 and floor['highSteps']==0 and all(
        not floor[k]['blocked'] and not any(floor[k]['metres'][t]for t in ('road','unsupported','overlap','other'))
        for k in ('centre','left','right')))
    out.update(name=name,mode='walk',arrived=actual,verifiedPavement=pavement,floor=floor,visits=measured,
        visited=len(measured),goals=measured,seed=data['seed'],commandToMove=out['firstKey'],timeToFix=out['firstImageSeconds'],
        trace=digest(NATIVE/f'{name}.json'),finalWorldDistance=scale(xy(samples[-1,2:4],data['goals'][-1])),
        limits='Offline motion. Ordered 3D goal visits, independent floor audit at 0.21 m left/right. Arrival and strict pavement checks are separate. No traffic or Android control.')
    if data['video']:out['video']=film(NATIVE/(name+'.webm'))
    save('sa-'+name,out)
    print('WALK',name,actual,pavement,len(measured),out['travelMetres'],out['finalWorldDistance'],out['firstKey'],flush=True)
    return out

def walk(name,spawn,goals,hour,weather,video,resources,*,prepare_only=False):
    if not re.fullmatch('walk-[a-z]{1,14}',name)or any((NATIVE/f'{name}{z}').exists()for z in ('.json','.webm','-reject.json','-ring.npz')):
        raise ValueError('Walking run id')
    bank,_,nav,surface=resources
    setup,scenario_info=setup_exterior(spawn,hour,weather)
    del spawn
    obs=Observer()
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground(),surface=True)as page:
        page.keyboard.press('F8',delay=78)
        page.wait_for_timeout(720)
        select_lens(page,1)
        cam=WideCamera(page,1)
        if video:
            from Field.sa_capture_ready import prepare
            media=prepare(page)
        cam.get()
        before=time.perf_counter()
        fix=locate(bank,page,cam,name)
        if not fix:raise ValueError('Unconfirmed starting location')
        foot,_,seed=fix
        if foot.scene is not bank.scene:raise ValueError('Expected resident world')
        start=foot.pos.copy()
        start[2]-=1.56
        line,marks,info=solve(nav,surface,start.tolist(),goals,scene=bank.scene)
        return follow_walk(page,cam,foot,bank,nav,surface,obs,name,hour,weather,video,goals,start,
                           line,marks,info,seed,before,prepare_only,media if video else None,scenario_info)

def follow_walk(page,cam,foot,bank,nav,surface,obs,name,hour,weather,video,goals,start,
                line,marks,info,seed,before,prepare_only,media,scenario_info):
    service=WalkFeedback(line,marks[1:])
    seed['controller']={n:digest(SOURCE/n)for n in ('sa_walk_command.py','sa_pilot.py')}
    seed.update(exterior=digest(SOURCE/'sa_water_scope.py'),singleMap=bank.load)
    if video:seed['captureSetup']=media
    if prepare_only:
        seed['prepared']=scale(time.perf_counter()-before)
        return dict(name=name,mode='walk',seed=seed,wall=seed['prepared'],planned=scale(line.total),
            stops=len(goals),requested=goals,walk=info,error=scale(xy(obs.skeleton[-1][2:4],start)))
    rows=[];changes=[]
    origin=time.perf_counter()
    seed['prepared']=info['ready']=scale(origin-before)
    print('walking',scale(line.total),'ready',seed['prepared'],flush=True)
    with record(page,name if video else None):
        reason=control(page,cam,foot,line.p,max(28.,24.+line.total*1.04),origin,changes,rows,None,service)
        page.wait_for_timeout(630)
    for q in rows:
        for k,v in q.items():
            if isinstance(v,np.generic):q[k]=v.item()
    result=dict(reason=reason,elapsed=scale(time.perf_counter()-origin),mission=scenario_info,
        light=[hour,weather],seed=seed,keys=changes,path=line.p,goals=goals,plan=info,video=video,prepare=bank.load,
        tracker=service.summary(),rows=rows,status=status(page),**obs.export(origin))
    write(NATIVE/(name+'.json'),result)
    return assess_walk(name,result,surface)
