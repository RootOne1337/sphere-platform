"""Candidate verification on sparsely sampled wide frames and a second independent set of bearings."""
from Field.sa_cells import *
from Field.refine import fit,measure
from Field.sa_vision import expose
from Field.stereo import partial_scene

def indices(sw,count=6,phase=0):
    frames,angles=sw.original
    nearest=np.abs((angles[None,:]+(np.arange(count)[:,None]+phase)*math.tau/count+math.pi)%math.tau-math.pi)
    return np.unique(nearest.argmin(1))

def level(scene,sw,eye,yaw,pitch,ids,w,*,robust=False):
    frames,angles=sw.original
    height=w*9//16;f=sw.focal640*w/640
    def compare(j):
        az=yaw+angles[j]
        b=expose(gray(cv2.resize(frames[j],(w,height),interpolation=cv2.INTER_AREA)))
        rgb,d,rays=scene.view(eye,az,pitch,w=w,h=height,focal=f)
        a=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
        return measure(a,b,d,rays,az,pitch,w,f,int(j))
    # Concurrent requests only on the already committed immutable world. A request
    # never runs from the scene's own ray workers.
    if getattr(scene,'threads',1)>1 and len(ids)>1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=3)as workers:
            parts=[q for q in workers.map(compare,ids)if q is not None]
    else:parts=[q for q in map(compare,ids)if q is not None]
    return fit(parts,nearest=2.2,robust=robust),parts

def converge(scene,sw,hit,levels=(192,288,448,576),count=6,alternate=False):
    tic=time.perf_counter();eye=np.array(hit.eye,float)
    yaw=hit.heading;q=sw.pitch;checks=[];finish=False
    for j,w in enumerate(levels):
        ids=indices(sw,count,.5*((j+int(alternate))%2))
        r,parts=level(scene,sw,eye,yaw,q,ids,w,robust=(j<2))
        checks.append(r)
        if not r:break
        d=np.asarray(r['shift'])
        if r['inliers']<30 or r['ratio']<.10 or r['views']<2:break
        if np.linalg.norm(d[:3])>1.3 or abs(d[2])>.34 or abs(d[3])>.10 or abs(d[4])>.05:break
        eye+=d[:3];yaw=angle(yaw+d[3]);q+=d[4]
        finish=w==levels[-1]
    return dict(eye=eye.tolist(),heading=yaw,pitch=q,checks=checks,accepted=bool(finish and r and r['accepted']),
        elapsed=scale(time.perf_counter()-tic))

def independent_test(scene,sw,o):
    used=set(indices(sw))|set(indices(sw,phase=.5))
    ids=np.asarray([i for i in range(len(sw.original[0]))if i not in used],int)
    if len(ids)<4:return {}
    ids=ids[np.linspace(0,len(ids)-1,min(6,len(ids))).round().astype(int)]
    r,parts=level(scene,sw,np.array(o['eye']),o['heading'],o['pitch'],ids,704)
    if not r:return {}
    p,d,right,ix=map(np.concatenate,zip(*parts))
    length=np.linalg.norm(p,axis=1)
    angle_err=np.linalg.norm(np.cross(p/length[:,None],d),axis=1)*201.
    bearing=np.arctan2(d[:,1],d[:,0])
    def measure_set(mask):
        m=mask&(angle_err<1.6)
        sectors=np.histogram(bearing[m],bins=12,range=(-math.pi,math.pi))[0]
        return dict(total=int(mask.sum()),agree=int(m.sum()),ratio=scale(m.sum()/max(1,mask.sum())),
              spread=int((sectors>=7).sum()),median=scale(np.median(angle_err[m]))if m.any()else None)
    all_points=measure_set(length>0)
    above=measure_set((length>=10.)&(p[:,2]>-.90))
    far=measure_set((length>=22.)&(p[:,2]>-.90))
    near=measure_set((length<14.)&(length>1.3))
    def strong(v,n,ratio,spread,err):
        return v['agree']>=n and v['ratio']>=ratio and v['spread']>=spread and v['median']<=err
    success=bool(r['accepted']and r['views']>=4 and np.linalg.norm(r['shift'][:3])<.046
        and abs(r['shift'][3])<.008 and strong(all_points,1000,.84,9,.44)
        and strong(near,275,.78,5,.50)and strong(above,230,.76,4,.55)and strong(far,65,.66,3,.60))
    return dict(passed=success,check=r,all=all_points,near=near,above=above,far=far,
            views=list(map(int,ids)))

def probe(bank,sw,budget=5.5):
    start=time.perf_counter()
    hits=bank.shortlist(sw);attempts=[];rooms=[];pose=None;verified=None
    rank=scale(time.perf_counter()-start)
    for hit in hits:
        if time.perf_counter()-start>budget-1.:break
        scene=next((s for e,s in rooms if xy(e,hit.eye)<8.),None)
        if scene is None:
            scene=partial_scene(hit.eye)
            rooms.append((hit.eye,scene));rooms=rooms[-2:]
        test=converge(scene,sw,hit)
        last=test['checks'][-1]
        area={};hold={}
        if test['accepted']and trusted(last):
            area=agreement(scene,test,sw)
            if not accepted_model(test,area):hold=independent_test(scene,sw,test)
        ok=bool(area and (accepted_model(test,area)or hold.get('passed',False)))
        attempts.append(dict(kind='dual',test=test,context=area,accept=ok,hold=hold,
            initial=dict(eye=hit.eye,score=hit.score,heading=hit.heading)))
        if ok:
            pose={k:test[k]for k in ('eye','heading','pitch')}
            verified=scene
            break
    return pose,verified,dict(accepted=bool(pose),fix=pose,attempts=attempts,rank=rank,
                elapsed=scale(time.perf_counter()-start),votes=[h.score for h in hits],catalogue=bank.places)

class VerifiedCells(Cells):
    locate=probe

def verify(version):
    from Field.sa_campaign import seal,decide_case,summarize
    jobs=seal();names=[j['id']for j in jobs]
    bank=VerifiedCells()
    print('cells ready',bank.size,bank.init,flush=True)
    for name in names:decide_case(bank,name,version)
    summarize(version,names)
def absent(version):
    from Field.sa_campaign import seal
    from Field.sa_long import cases
    from copy import copy
    sites=fixtures()
    known={k:read(RUNS/f'{n}.json')['request'][0]for k,(n,_,_)in cases.items()}
    known['yard']=read(SOURCE_GAME/'sphere-route.json')['start']
    bank=VerifiedCells()
    rows=[]
    for job in seal():
        miss=int(np.argmin(np.linalg.norm(sites-known[job['fixture']],axis=1)))
        keep=bank.group!=miss
        temp=copy(bank)
        temp.group=bank.group[keep];temp.eyes=bank.eyes[keep];temp.bank=bank.bank[keep];temp.places-=1
        sw,_=raw_sweep(*packet(job['id']),job['optics'])
        _,_,r=temp.locate(sw)
        rows.append(dict(id=job['id'],checked=len(r['attempts']),elapsed=r['elapsed'],accepted=r['accepted']))
        print('EXCLUDED',rows[-1],flush=True)
    save('sa-negative-'+version,dict(rows=rows,incorrect=sum(r['accepted']for r in rows)))
if __name__=='__main__':
    if '--exclude'in sys.argv:absent(sys.argv[1])
    else:verify(sys.argv[1])
