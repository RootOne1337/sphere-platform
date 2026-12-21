"""Cold fix with no area hint. Context checks are independent of the sparse point optimizer."""
from Field.spectrum import *
from Field.context import agreement

def independent_support(context):
    """Allow a narrow view only when the rest of the panorama agrees.
    Dense matches on nearby, repeated walls cannot stand in for remote views.
    """
    strata=context.get('witnesses')
    if not strata or len(strata)!=4:return False
    far=strata[1]
    # A repeated pavement can fill all sixteen sectors. Reject a visual contradiction
    # seen across multiple distant bearings even if the ground score is unanimous.
    if far['votes']>=3 and not far['confirmed']and (far['total']or 0.)<.08:return False
    covered=(context.get('p10')or 0.)>=.4 and context.get('positive',0)>=15
    distributed=far['confirmed']>=3 and far['strong']>=1 and far['pixels']>=500
    return covered or distributed

def accepted_model(attempt,context):
    # A perfectly repeated canopy or facade need not localise its wider surroundings.
    last=attempt['checks'][-1]
    if not last or len(attempt['checks'])<2 or not last['accepted']:return False
    if last['ratio']<.52 or last['views']<3 or last['inliers']<120:return False
    if np.linalg.norm(last['shift'][:3])>.25 or abs(last['shift'][3])>.025:return False
    if (context.get('total')or 0.)<.51 or context['positive']<13 or context['strong']<5:return False
    if (context.get('p10')or 0.)<.24:return False
    return independent_support(context)

def basis(images):
    try:return observe(images)
    except ValueError:
        # Only for a known equal-increment camera motor. Neither pitch nor absolute north is provided.
        initial=-np.arange(len(images))*math.tau/len(images)
        images,az,pitch=canonical(images,*adjust(images,initial)[:3])
        return observe(images,calibrated=(az,pitch))

def pool(bank,sweep,k=64):
    heads={}
    for channel,desc in variants(sweep):
        if channel not in ('lum','sky'):continue
        raw=bank.evaluate(desc)
        heads[channel]=bank.select(raw,k,4.)
        heads[channel+'N']=bank.select(raw*bank.factor,k,4.)
    return ballot(heads)

def ballot(heads):
    scores={}
    for chan,hits in heads.items():
        seen=set()
        for rank,h in enumerate(hits):
            group=next((x for x in scores if math.dist(h.eye,scores[x][1].eye)<3.8 and abs(angle(h.heading-scores[x][1].heading))<.2),None)
            if group is None:
                group=(chan,rank);scores[group]=[0.,h,rank]
            if group in seen:continue
            seen.add(group)
            scores[group][0]+=(1.03 if chan=='skyN'else 1)/(2.+rank)
            if rank<scores[group][2]:scores[group][1:]=[h,rank]
    return [v[1] for v in sorted(scores.values(),key=lambda item:-item[0])]

def locate_sweep(bank,sweep,budget=8.,attempts=3,ranker=pool,verify_candidate=verify):
    start=time.perf_counter()
    hits=ranker(bank,sweep)
    ranked=time.perf_counter()
    log=[];accepted=None;scene=None;anchor=None
    for hit in hits[:attempts]:
        tick=time.perf_counter()
        if log and tick-start>budget-1.6:break
        if scene is None or math.dist(anchor,hit.eye)>16.:
            scene=None
            scene=new_scene(hit.eye)
            anchor=hit.eye
        loaded=time.perf_counter()
        trial=verify_candidate(scene,hit,sweep)
        area={}
        if trial['checks'][-1]and trial['checks'][-1]['ratio']>.32:
            area=agreement(scene,trial,sweep)
        okay=accepted_model(trial,area)
        log.append(dict(initial=asdict(hit),test=trial,context=area,accept=okay,load=scale(loaded-tick)))
        if okay:
            accepted=dict(eye=trial['eye'],heading=trial['heading'],pitch=trial['pitch'])
            break
    if not accepted:scene=None
    return accepted,scene,dict(accepted=accepted is not None,fix=accepted,attempts=log,rank=scale(ranked-start),
            elapsed=scale(time.perf_counter()-start),candidates=[asdict(v)for v in hits[:32]])

def cold(bank,images,budget=8.,attempts=3):
    t=time.perf_counter()
    try:
        sweep=basis(images)
    except ValueError as ex:
        return None,None,dict(accepted=False,fix=None,error=str(ex),total=scale(time.perf_counter()-t))
    normalized=time.perf_counter()
    estimate,scene,report=locate_sweep(bank,sweep,budget-(normalized-t),attempts)
    report.update(calibration=scale(normalized-t),total=scale(time.perf_counter()-t))
    return estimate,scene,report

if __name__=='__main__':
    bank=Spectrum()
    for tag in sys.argv[1:]:
        fix,scene,report=cold(bank,get_images(tag))
        print(tag,fix,report['total'],[(r['test']['accepted'],r['context'].get('total'))for r in report.get('attempts',[])],flush=True)
        write(RUNS/(tag+'-cold.json'),report)
        del scene
