"""Visual localization on the full map with no place, route or spawn input.
Measurement, map index and camera calibration are the only inputs at inference.
"""
from Field.sa_basin import *
from Field.sa_material_pose import Patch,SurfaceSearch
from Field.periods import axis_shifts,network_segments
from Field.sa_lighting import prepare_maps,proposals,angular,choose,separated,repeat_check
from concurrent.futures import ThreadPoolExecutor

def longitudinal(scene,sw,out):
    """For sparse roads a dense geometry test is required as well as a unique view.
    Benchmark shifted positions even when the pavement fits the central hypothesis well.
    """
    if out['accept']or not out['hold']:return
    hold=out['hold'];area=out['context'];check=hold['check']
    if not check['accepted']or check['views']<4 or np.linalg.norm(check['shift'][:3])>.021 or abs(check['shift'][3])>.005:return
    def support(q,count,ratio,spread,median):
        return q['agree']>=count and q['ratio']>=ratio and q['spread']>=spread and q['median']<=median
    if not support(hold['all'],2400,.935,10,.48)or not support(hold['near'],1850,.94,7,.49):return
    if not support(hold['above'],45,.76,3,.69)or not support(hold['far'],24,.75,1,.70):return
    if (area.get('total')or 0.)<.395:return
    # In a closed yard a 360-degree near facade may leave very little distant evidence.
    if support(hold['above'],480,.945,10,.48)and support(hold['far'],50,.88,2,.48)and area['total']>.58:
        out.update(accept=True,distinct='surrounding structures')
        return
    r=out['test'];opts=axis_shifts(scene,r['eye'],step=.5)
    if len(opts)<24:return
    rows=np.array([[*e,r['heading'],0.,0.]for e in [r['eye']]+[a[0]for a in opts]],'f')
    v,e,ids=order_set(scene,sw,rows,384,FINE,2)
    k=int(np.where(ids==0)[0][0]);peers=e[ids!=0]
    gap=e[k]-peers.max(axis=0)
    out['competition']=dict(rank=k+1,compared=len(opts),detail=scale(e[k,3]),margin=scale(gap[0]),
        highPass=scale(gap[3]),gradient=scale(gap[2]),facade=scale(e[k,5]))
    if k or gap[0]<.061 or gap[3]<.048 or gap[2]<.045 or e[k,5]<.086:return
    if e[k,0]<.245 and (not support(hold['above'],470,.82,8,.69)or gap[5]<.03):return
    out.update(accept=True,distinct='road translations')

class Global(Enhanced):
    def __init__(self,*,renderer=WorldRays):
        started=time.perf_counter()
        prepare_maps(self)
        self.material=Patch(SurfaceSearch())
        self.eyes=self.map.eyes
        network_segments()
        self.scene=renderer()
        score_all(np.zeros((1,5,8,3),'f'),np.ones((1,5,8),'f'),np.zeros((5,8,3),'f'),LAT[:5],1)
        self.init=scale(time.perf_counter()-started)
        self.deviceBytes+=self.material.features.bank.size+self.material.features.norms.size
        print('full-map ready',len(self.eyes),self.init,'index bytes',self.deviceBytes,flush=True)
    def locate(self,sw):return search(self,sw)
    def close(self):self.scene.close()

def search(bank,sw,budget=5.56):
    start=time.perf_counter()
    with ThreadPoolExecutor(max_workers=1)as pool:
        future=pool.submit(bank.material.search,sw)
        first,rows,details,src=collect(bank,sw)
        src['candidates']=np.array([list(h.eye)+[h.heading,h.score,0]for h in first],dtype='f')
        try:points,stats=future.result()
        except ValueError as ex:
            if str(ex)!='No visual features':raise
            points=[];stats=dict(unavailable=True)
    details['surface']=stats
    scene=bank.scene;attempts=[];seen=[];progress=[];fix=None
    def left():return budget-(time.perf_counter()-start)
    def stage(name,values,n,minimum=-5):
        nonlocal fix
        before=left()
        for row in values[:n]:
            if fix or left()<.37:break
            if row[4]<minimum:continue
            if any(math.dist(q[:3],row[:3])<.17 and abs(angle(q[3]-row[3]))<.018 for q in seen):continue
            seen.append(row)
            result=prove(scene,sw,row)
            result['kind']=name
            separated(scene,sw,result)
            longitudinal(scene,sw,result)
            repeat_check(scene,sw,result)
            if hasattr(bank,'evidence'):bank.evidence(sw,result)
            attempts.append(result)
            if result['accept']:
                fix={k:result['test'][k] for k in ('eye','heading','pitch')}
        progress.append(dict(stage=name,at=scale(budget-left()),duration=scale(before-left()),count=len(seen)))
    stage('reproject',rows,1)
    if not fix:
        with ThreadPoolExecutor(max_workers=1)as executor:
            compact=hasattr(bank,'supplement')
            optional=executor.submit(bank.supplement,sw) if compact else executor.submit(proposals,bank,sw)
            if len(points)and left()>.66:
                v,_,_=order_set(scene,sw,points,144,LAT)
                stage('surface',v,2,.135)
            if not fix and left()>.72:
                v,s,_=consensus(src)
                details['votes']=scale(s[0])
                ranked=shortlist(scene,sw,src,v[0])
                stage('votes',ranked,3,.128)
            # Additional whole-map rotation peaks while the GPU measures fine detail.
            # No previous place is allowed to suppress the rest of the map.
            if not fix and left()>1.4 and time.perf_counter()-start < details['elapsed']+1.:
                other=unique(np.vstack([src['slope'][:206],src['scaled'][:90],
                       src['hedges'][:75],src['nedges'][:60],src['color'][:50,:6]]),398)
                v,e,_=order_set(scene,sw,other,144,LAT)
                stage('fine bearings',v,4,.195)
                if compact and not fix:src['bearings']=v[:12]
            extra,details['angular']=optional.result()
        if compact and not fix and left()>.87:
            reduced=bank.rank(sw,extra,src)
            stage('metre',reduced,5,.090)
        if not compact and not fix and left()>.55:
            v,e=angular(scene,sw,src,extra)
            if v[0,4]>.207:
                stage('grid',v,2,.203)
            if not fix and left()>.63:
                stage('detail',choose(scene,sw,v,e),4,.104)
    if not fix and left()>1.:
        values,evidence,_=order_set(scene,sw,merge(src),144,LAT)
        stage('field',values,3,.109)
    if not fix:stage('second',rows[1:],6)
    return fix,scene if fix else None,dict(accepted=bool(fix),fix=fix,attempts=attempts,stages=progress,
            sampling=details,elapsed=scale(time.perf_counter()-start))

def tune(version,names):
    from Field.sa_campaign import summarize,decide_case
    with closing(Global())as bank:
        for name in names:decide_case(bank,name,version,search)
    return summarize(version,names)

if __name__=='__main__':
    from Field.sa_blind import evaluate
    from Field.sa_new_sites import MANIFEST
    name=sys.argv[1]
    if sys.argv[2]=='test':evaluate(name,search,Global,MANIFEST)
    elif sys.argv[2]=='base':evaluate(name,search,Global)
    elif sys.argv[2]=='tune':
        tune(name,sys.argv[3:]or [f'district-{k:02d}'for k in range(24)]+[f'offset-{k:02d}'for k in range(14)])
    else:raise ValueError('Specify cohort')
