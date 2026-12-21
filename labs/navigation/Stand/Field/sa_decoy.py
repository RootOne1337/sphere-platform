"""Adversarial calibration on previously scored packets only.
Offer the verifier displaced copies of the correct local terrain and high-ranking remote confusers.
Do not measure retrieval performance with this test.
"""
from Field.sa_global import *
from Field.periods import shifts
from Field.sa_benchmark import grade
from Field.sa_separation import clear_body,confirm
from Field.sa_landmarks import verify as landmarks
from Field.sa_relief import verify as relief
from Field.sa_twins import challenge

def wrong(scene,sw,name,r):
    origin=np.array(r[13:16])
    yaw=math.atan2(r[17],r[16])
    options=shifts(scene,origin,span=25.)[:9]
    options+=axis_shifts(scene,origin,span=25.,step=.5)
    results=[]
    if options:
        rows=np.array([[*p,yaw,c,0.]for p,c in options if xy(p,origin)>3.2],'f').reshape(-1,6)
        if len(rows):
            ranked=order_set(scene,sw,rows,288,FINE,2)[0]
            direct=spaced(ranked,3,radius=2.1)
            results.extend(('adjacent',p)for p in direct)
    ishold=name.startswith('hold-')
    with np.load(cache('p1' if ishold else 'p2',name),allow_pickle=False)as data:
        pts=data['iter3']if ishold else data['values']
        far=pts[np.linalg.norm(pts[:,:2]-origin[:2],axis=1)>50.]
        results.extend(('remote',p)for p in spaced(far,3,radius=30.,deg=35.))
    out=[]
    for group,row in results:
        attempt=prove(scene,sw,row)
        base=attempt['accept']
        separated(scene,sw,attempt)
        longitudinal(scene,sw,attempt)
        repeat_check(scene,sw,attempt)
        if attempt.get('hold')and clear_body(attempt):confirm(scene,sw,attempt)
        landmarks(scene,sw,attempt)
        relief(scene,sw,attempt)
        if attempt.get('accept'):challenge(scene,sw,attempt)
        pose=attempt['test']
        dx=scale(xy(pose['eye'],origin))
        dh=scale(math.degrees(abs(angle(pose['heading']-yaw))))
        out.append(dict(kind=group,initial=scale(xy(origin,row)),error=dx,angle=dh,selected=attempt['accept'],
                baseline=base,failed=attempt['accept']and (dx>2 or dh>5.),geometric=bool(attempt['hold'])))
    return out

def verify(version):
    dest=RESULTS/f'summary-sa-confusers-{version}.json'
    if dest.exists():raise FileExistsError(dest)
    rows=[]
    with closing(WorldRays())as world:
        for name in [f'district-{k:02d}'for k in range(24)]+[f'offset-{k:02d}'for k in range(14)]+[f'hold-{k:02d}'for k in range(24)]:
            ishold=name.startswith('hold-')
            if not cache('p1'if ishold else 'p2',name).exists():continue
            prior='native-hold1'if ishold else 'all-a'
            if not (NATIVE/f'{name}-{prior}.json').exists():raise ValueError('Not a scored packet')
            grade(name,prior)
            q=next(p for p in read(NATIVE/f'{name}-truth.json')['skeleton']if p[0]>=0)
            sw,_=raw_sweep(*packet(name),1)
            group=wrong(world,sw,name,q)
            rows.extend(dict(r,id=name) for r in group)
            print(name,len(group),sum(r['failed']for r in group),flush=True)
    stats={}
    for group in ('adjacent','remote'):
        sample=[r for r in rows if r['kind']==group]
        stats[group]=dict(count=len(sample),passedGeometry=sum(r['geometric']for r in sample),
            selected=sum(r['selected']for r in sample),incorrect=sum(r['failed']for r in sample))
    write(dest,dict(calibration=True,stats=stats,samples=rows,code=digest(SOURCE/'sa_global.py'),
        gates=digest(SOURCE/'sa_separation.py'),objects=digest(SOURCE/'sa_landmarks.py'),twins=digest(SOURCE/'sa_twins.py'),
        terrain=digest(SOURCE/'sa_relief.py')))
    print(stats,flush=True)
if __name__=='__main__':verify(sys.argv[1])
