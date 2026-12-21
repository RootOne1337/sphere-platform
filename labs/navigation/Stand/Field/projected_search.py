"""Use projected appearance for alignment, then require an independent multi-view verification.
The simulation camera and the evaluation labels are not available at inference.
"""
from Field.merge import *
from Field.project import slide,sc

def partial_scene(eye):
    x,y=eye[:2]
    return sc.Scene((x-30.,x+30.,y-30.,y+30.),REV,texture_limit=256)

def prove(scene,hit,sweep,*,allow_sift=False,floating=False):
    started=time.perf_counter()
    initial,report=slide(scene,hit,sweep,window=6.6,floating=floating)
    strength=report.get('correlation',-1)
    if allow_sift and strength<.415:
        trial=verify(scene,hit,sweep)
    elif strength>=.24:
        trial=refine(scene,initial,sweep.images,sweep.angles,sweep.pitch)
        last=trial['checks'][-1]
        if last and last['ratio']>.33 and (np.linalg.norm(last['shift'][:3])>.022 or last['spread']<1.6):
            # A large correction can make two optical iterations look consistent at a displaced pose.
            # Re-seed with descriptor correspondences and require convergence again.
            trial=verify(scene,Hit(hit.index,trial['eye'],trial['heading'],hit.score),sweep)
    else:
        trial=dict(checks=[None],accepted=False)
    area={}
    if trial['checks'][-1]and trial['checks'][-1]['ratio']>.32:
        area=agreement(scene,trial,sweep)
    last=trial['checks'][-1]
    ok=accepted_model(trial,area)and bool(np.linalg.norm(last['shift'][:3])<.045)
    trial.update(projection=report,proposed=asdict(initial),total=scale(time.perf_counter()-started))
    return trial,area,ok

def check_list(hits,sweep,start,budget=8.,attempts=10):
    logged=[];rooms=[];accepted=None;scene=None;ranked=time.perf_counter()
    for j,h in enumerate(hits[:attempts]):
        t=time.perf_counter()
        if j>0 and t-start>budget-.85:break
        match=next((k for k,(eye,s)in enumerate(rooms)if math.dist(h.eye,eye)<39.),None)
        if match is None:
            if len(rooms)>=2:rooms.pop(0)
            scene=None
            scene=partial_scene(h.eye)
            rooms.append((h.eye,scene))
        else:
            rooms.append(rooms.pop(match))
            scene=rooms[-1][1]
        loaded=time.perf_counter()
        trial,area,okay=prove(scene,h,sweep,allow_sift=(j==0))
        logged.append(dict(initial=asdict(h),test=trial,context=area,accept=okay,load=scale(loaded-t)))
        if okay:
            accepted=dict(eye=trial['eye'],heading=trial['heading'],pitch=trial['pitch'])
            break
    if not accepted:scene=None
    rooms.clear()
    return accepted,scene,dict(accepted=accepted is not None,fix=accepted,attempts=logged,rank=scale(ranked-start),
            elapsed=scale(time.perf_counter()-start),candidates=[asdict(v)for v in hits[:32]])

def arrange(main,alternate):
    result=[]
    # Give both maps a chance before expanding spatially correlated clusters.
    # Projection can recover several metres along a road. Avoid sampling the same interval twice.
    for candidate in main[:3]+alternate[:7]+main[3:12]+alternate[7:]+main[12:]:
        if any(math.dist(candidate.eye,p.eye)<6. and abs(angle(candidate.heading-p.heading))<.095 for p in result):continue
        result.append(candidate)
        if len(result)>=40:break
    return result

def list_hits(bank,sweep):
    ranks=bank.candidates(sweep)
    voters={name[2:]:v for name,v in ranks.items()if name.startswith('q4')}
    return arrange(leaders(ranks),ballot(voters))

def panoramic(bank,sweep,budget=8.,attempts=12):
    t=time.perf_counter()
    return check_list(list_hits(bank,sweep),sweep,t,budget,attempts)

def locate(bank,images,budget=8.):
    return cold_start(bank,images,budget,search=panoramic)

def replay(tag,version='g3',only_failed=False):
    index={r['id']:r['record']for r in read(RUNS/f'{version}-{tag}.json')}
    entries=[]
    for key,batch in data(tag):
        if key not in index:continue
        row=index[key]
        if 'candidates'not in row or (only_failed and row['accepted']):continue
        hits=[Hit(**v)for v in row['candidates']]
        t=time.perf_counter()
        sweep=calibrate(batch,tag)
        fix,scene,log=check_list(hits,sweep,t-row['rank'])
        del scene
        log.update(total=scale(time.perf_counter()-t+row['rank']),replay=True)
        print(tag,key,log['accepted'],len(log['attempts']),log['total'],flush=True)
        entries.append(dict(id=key,record=log))
    write(CACHE/f'projected-{version}-{tag}.json',entries)
    if tag!='real':
        scores=grade_all(tag,entries)
        print('correct',sum(r['accepted']and r['distance']<.5 for r in scores),
              'mistakes',[r for r in scores if r['accepted']and(r['distance']>.5 or r['heading']>3.)],flush=True)

if __name__=='__main__':
    if '--replay'in sys.argv:
        replay('departures')
        replay('survey','g2',True)
        replay('real')
    else:
        bank=MapSearch()
        for tag in sys.argv[1:]or ['departures','survey','real','classic','blind-v2','holdout-v3','retained']:
            run(bank,tag,'g4',search=panoramic)
