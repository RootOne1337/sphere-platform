"""One visual start, shared lookup for two atlas scales, RGB-D refinement and final geometric proof."""
from Field.multilight import *
from Field.fast_roof import FastRoof
from Field.neighborhood import ColorMap,pools
from Field.parallax import pool as cull,Reproject
from Field.projected_search import arrange,leaders,ballot,partial_scene
from Field.refine import refine
from Field.context import agreement
from Field.finder import accepted_model

class Atlas(LightingMap):
    profile=ColorMap
    def __init__(self):
        started=time.perf_counter()
        super().__init__()
        self.roof=FastRoof(self.detail)
        self.map=self.profile(self.wide.eyes,self.detail.ctx)
        self.warp=Reproject(self.map.color,self.map.depth,self.map.ctx)
        self.deviceBytes+=self.roof.bytes
        self.init=scale(time.perf_counter()-started)
        print('3d loaded',self.init,self.deviceBytes,flush=True)

def global_pool(bank,sweep,n=160):
    record={};hits={}
    def collect(catalog,q,name,base=None):
        raw=catalog.evaluate(q);score=raw*catalog.factor
        if base:
            hits[base]=catalog.select(raw,64,4.)
            hits[base+'N']=catalog.select(score,64,4.)
        if name in ('hedges','nlow'):hits[name]=catalog.select(score,16,6.)
        ids=np.argpartition(score,-n)[-n:]
        sel=ids[np.argsort(-score[ids])]
        units=144 if hasattr(catalog,'ids')else 192
        where=catalog.ids[sel]if units==144 else sel
        record[name]=np.column_stack([catalog.eyes[sel],catalog.heading[sel].astype(float)*math.tau/units,
                                      score[sel],where]).astype('f')
    for channel,desc in variants(sweep):
        if channel in ('lum','sky'):collect(bank.wide,desc,'q'+channel,'q4'+channel)
    for channel,desc in horizon.signatures(sweep):
        collect(bank.detail,desc,'h'+channel,channel)
    d=dict(channels(sweep))
    collect(bank.detail,d['edges'],'hedges');collect(bank.neutral,d['low'],'nlow')
    edges,low=hits.pop('hedges'),hits.pop('nlow')
    votes={name[2:]:v for name,v in hits.items()if name.startswith('q4')}
    first=prioritize(arrange(leaders(hits),ballot(votes)),edges,low)
    return first,record,d

def broaden(bank,sweep,record,extra,n=140):
    t=time.perf_counter()
    for name,catalog in [('htint',bank.detail),('nedges',bank.neutral)]:
        raw=catalog.evaluate(extra[name[1:]])*catalog.factor
        idx=np.argpartition(-raw,n)[:n];sel=idx[np.argsort(-raw[idx])]
        record[name]=np.column_stack([catalog.eyes[sel],catalog.heading[sel].astype(float)*math.tau/192,raw[sel],sel]).astype('f')
    roof=bank.roof.evaluate(sweep,n)
    pts=pools(record,roof,n)
    before=time.perf_counter()
    result,delay,samples=bank.map.locate(pts,sweep,return_samples=True)
    candidates=cull(result,getattr(bank,'per_channel',130))
    stages,times=bank.warp.solve(candidates,sweep,extra=True,samples=samples,
                                beam=getattr(bank,'beam',(112,40,40)))
    rows=stages[-1]
    output=[]
    for row in rows:
        h=Hit(int(row[5]),row[:3].tolist(),angle(float(row[3])),float(row[4]))
        if any(math.dist(h.eye,p.eye)<1.9 and abs(angle(h.heading-p.heading))<.055 for p in output):continue
        output.append(h)
    return output,dict(more=scale(before-t),delay=delay,stages=times,raw=len(pts),seeds=len(candidates),
            elapsed=scale(time.perf_counter()-t))

def verify_close(scene,h,sweep):
    t=time.perf_counter()
    trial=refine(scene,h,sweep.images,sweep.angles,sweep.pitch)
    last=trial['checks'][-1]
    area={}
    if last and last['ratio']>.32:area=agreement(scene,trial,sweep)
    ok=accepted_model(trial,area)and bool(np.linalg.norm(last['shift'][:3])<.045)
    trial.update(total=scale(time.perf_counter()-t))
    return trial,area,ok

def locate_sweep_3d(bank,sweep,budget=8.,attempts=8,*,early=True):
    tick=time.perf_counter()
    baseline,record,desc=global_pool(bank,sweep)
    ranked=time.perf_counter()
    trial_list=[];rooms=[];hitlist=[];extension=None
    def check(h,kind):
        nonlocal rooms
        t=time.perf_counter()
        j=next((k for k,(eye,s)in enumerate(rooms)if math.dist(h.eye,eye)<28.),None)
        if j is None:
            if len(rooms)>=2:rooms.pop(0)
            scene=partial_scene(h.eye)
            rooms.append((h.eye,scene))
        else:
            rooms.append(rooms.pop(j));scene=rooms[-1][1]
        loaded=time.perf_counter()
        if kind=='parallax':
            trial,area,okay=verify_close(scene,h,sweep)
        else:
            trial,area,okay=prove(scene,h,sweep,allow_sift=(kind!='extra'),floating=True)
        if not okay and getattr(bank,'additional',None) is not None:
            okay=bank.additional(scene,trial,area,sweep)
        if okay and hasattr(bank,'verified'):
            okay=bool(bank.verified(trial))
            if not okay:trial['rejection']='insufficient_measurement_agreement'
        if hasattr(bank,'road_check'):
            replacement=bank.road_check(scene,sweep,trial,area,okay,budget-(time.perf_counter()-tick))
            if replacement is not None:
                trial,area,okay=replacement
                kind+='-road'
        trial_list.append(dict(initial=asdict(h),test=trial,context=area,accept=okay,load=scale(loaded-t),kind=kind))
        if okay:return dict(eye=trial['eye'],heading=trial['heading'],pitch=trial['pitch']),scene
        return None,None
    def answer(fix,scene):
        return fix,scene,dict(accepted=fix is not None,fix=fix,attempts=trial_list,rank=scale(ranked-tick),
                 elapsed=scale(time.perf_counter()-tick),candidates=[asdict(v)for v in hitlist[:30]],second=extension)
    if early:
        h=baseline[0];hitlist.append(h)
        fix,scene=check(h,'global')
        if fix:return answer(fix,scene)
    if time.perf_counter()-tick<budget-2.:
        hits,extension=broaden(bank,sweep,record,desc)
    else:hits=[]
    hitlist.extend(hits);hitlist.extend(baseline)
    start=1 if early else 0
    plan=[(h,'parallax')for h in hits[:1]]+[(h,'reproject')for h in hits[:1]]
    plan+=[(h,'extra')for h in baseline[start:start+2]]+[(h,'parallax')for h in hits[1:3]]
    plan+=[(h,'extra')for h in baseline[start+2:]]
    for h,mode in plan:
        if len(trial_list)>=attempts or (trial_list and time.perf_counter()-tick>budget-.67):break
        fix,scene=check(h,mode)
        if fix:return answer(fix,scene)
    return answer(None,None)

def locate_3d(bank,images,budget=8.):
    return cold_start(bank,images,budget,search=locate_sweep_3d)

def run_set(tags,version='g6',subset=False):
    bank=Atlas()
    for tag in tags:
        ids=None
        if subset:
            ids=[p['id']for p in read(RUNS/f'g5-{tag}.json')if not p['record']['accepted']]
        run(bank,tag,version,ids=ids,search=locate_sweep_3d)
if __name__=='__main__':
    args=sys.argv[1:]
    if args and args[0]=='test':run_set(args[1:]or ['unseen'],'p6',True)
    else:run_set(args or ['unseen','survey','departures'])
