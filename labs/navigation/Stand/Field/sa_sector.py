"""Early Android bearings. A diagnostic estimate cannot authorise movement."""
from Field import *
from Field.sa_opening import capture,frames_for,captures
from Field.sa_mobile_global import query,candidates,score_all,LAT,Fold,WorldRays
from Field.sa_arc_proof import approach,validate,twins
from Field.sa_structures import trusted,evidence
from Field.sa_solids import volumes
from contextlib import closing
from itertools import combinations
import re

def independent(probes):
    # Three independently aligned camera frames. Strong individual fits and
    # a centrally held image are mandatory for a short observation.
    stable=[r for r in probes if r['stable']and r['usable']]
    for group in combinations(stable,3):
        spread=sorted(abs(math.degrees(angle(u['az']-v['az'])))for u,v in combinations(group,2))
        if spread[0]<12 or spread[-1]<29.:continue
        middle=[r for r in group if r['heldout']and not r['initial']]
        if not middle:continue
        pts=np.array([r['eye']for r in group])
        diameter=np.linalg.norm(pts[:,None]-pts[None,:],axis=2).max()
        if diameter>.07:continue
        return dict(frames=[r['frame']for r in group],cameraXYZ=np.median(pts,axis=0).round(5).tolist(),
                    span=scale(spread[-1]),diameter=scale(diameter))

def verify(scene,sw,pose):
    validate(scene,sw,sw.client,pose)
    group=independent(pose.get('probes',[]))
    if not group:return
    stats=evidence(scene,sw,pose)
    pose['structures']=stats
    if not trusted(stats,group['frames']):return
    if stats['blocks']<3 or stats['families']<4 or stats['instances']<5:return
    others=twins().infer(pose['eye'],pose['az'])
    if others:
        pose['otherDistricts']=len(others)
        return
    return dict(group,az=pose['az'],pitch=pose['pitch'],families=stats['families'],anchors=stats['count'])

def estimate(scene,bank,sw,budget):
    start=time.perf_counter()
    groups,view=query(bank,sw)
    rows=candidates(scene,sw,groups)
    stage=scale(time.perf_counter()-start)
    attempts=[];guess=None
    for i,c in enumerate(rows[:16]):
        if time.perf_counter()-start>budget-.45:break
        pose=approach(scene,sw,c)
        if not pose:continue
        if any(xy(pose['eye'],a['eye'])<.13 and abs(angle(pose['az']-a['az']))<.009 for a in attempts):continue
        pose.update(rank=i+1)
        attempts.append(pose)
        guess=verify(scene,sw,pose)
        if guess:break
    return dict(guess=guess,rank=stage,visible=view,attempts=attempts,seconds=scale(time.perf_counter()-start),
                leaders=rows[:16].tolist())

def trial(tag,ids):
    if not re.fullmatch('[a-z0-9-]+',tag)or len(set(ids))!=len(ids):raise ValueError('Run name or video list')
    dest=RESULTS/f'summary-sa-sector-{tag}.json'
    traces=CACHE/f'sector-{tag}.json'
    if traces.exists()or dest.exists():raise FileExistsError(tag)
    started=time.perf_counter()
    bank=Fold()
    bank.evaluate(np.random.default_rng(2160).normal(size=(16,192)).astype('f'))
    events=[];detail=[]
    with closing(WorldRays())as scene:
        twins();volumes()
        score_all(np.zeros((1,5,8,3),'f'),np.ones((1,5,8),'f'),np.zeros((5,8,3),'f'),LAT[:5],1)
        init=scale(time.perf_counter()-started)
        for i in ids:
            path=captures()[i]
            src=digest(path)
            with frames_for(path,.031,False)as frames:
                sw,cal,info=capture(frames,latest=6.9,target=33.,sector=True)
            row=dict(index=i,source=src,**info,guess=None)
            if sw:
                used=info['ready']+cal['seconds']
                tic=time.perf_counter()
                try:record=estimate(scene,bank,sw,max(0.,9.85-used))
                except ValueError as ex:record=dict(guess=None,reason=str(ex)[:180])
                elapsed=scale(used+time.perf_counter()-tic)
                detail.append(dict(index=i,record=record,calibration=cal))
                row.update(coverage=cal['coverage'],elapsed=elapsed,guess=record['guess'],timely=bool(record['guess']and elapsed<=10.))
                if not record['guess']:row.update(reason=record.get('reason','insufficient independent structures or camera bearings'))
            events.append(row)
            print('SECTOR',i,info['peak'],row.get('elapsed'),str(row['guess']or row.get('reason'))[:156],flush=True)
    write(traces,detail)
    save('sa-sector-'+tag,dict(count=len(events),guesses=sum(bool(r['guess'])for r in events),observations=events,
        warmUp=init,evidence=digest(traces),permitMotion=False,method=digest(Path(__file__)),
        limits='Diagnostic partial field of view on held recordings. Uses an extra independent object test. No server ground truth. These guesses are not added to the 55 degree baseline.'))

if __name__=='__main__':trial(sys.argv[1],list(map(int,sys.argv[2:]))or list(range(len(captures()))))
