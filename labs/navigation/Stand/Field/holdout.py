"""Spatially separated test. Freeze random choices before capturing any image.
One sweep per location, stratified by motion class and local structural density.
"""
from Field import *
from Field.util_inputs import put
from Field.render import viewer,load_area,decode,image_bytes,cv2
from Field.walknet import walking_mesh,landmarks
from Field.lanes import road_nav,level
from Field.campaign import PROFILES
from Field.evidence import WALK,KNOWN,PAINT
from scipy.spatial import cKDTree
import secrets

ROOT=RUNS/'unseen'
TICKET=ROOT/'plan.json'

def exclusions(extended=False,later=False):
    pts=[]
    for name in WALK+KNOWN+PAINT:
        pts.append(np.load(RUNS/(name+'.npz'))['pose'][::15,1:3])
    for name in (WORLD,WORLD/'blind-v2',WORLD/'holdout-v3'):
        pts.append([q['eye'][:2]for q in read(name/'truth.json')['cases']])
    pts.append([q['pos'][:2]for q in read(RESULTS/'summary-evidence.json')['captures']])
    if extended:
        for paths in ['block-*-*.npz','safe-block-*-*.npz','outer-*.npz','sweep-*.npz']:
            for f in sorted(RUNS.glob(paths)):
                with np.load(f)as trace:
                    if 'pose' in trace:pts.append(trace['pose'][::15,1:3])
        for filename in ['departures/truth.json','sweeps/truth.json','unseen/plan.json']:
            rows=read(RUNS/filename)
            if isinstance(rows,dict):rows=rows['cases']
            pts.append([r['pos'][:2]for r in rows])
    if later:
        pts.append([r['pos'][:2]for r in read(RUNS/'far/plan.json')['cases']])
        for path in sorted(RUNS.glob('live-block-*.npz')):
            with np.load(path)as trace:
                if 'pose'in trace:pts.append(trace['pose'][::15,1:3])
    return cKDTree(np.vstack(pts))

def plan(seed,n=18,*,root=ROOT,separation=195,prior=120):
    ticket=root/'plan.json'
    if ticket.exists():raise FileExistsError(ticket)
    if root.name not in ('unseen','far','roam')or root.parent!=RUNS:raise ValueError('Unexpected packet root')
    prefix=dict(unseen='U',far='F',roam='R')[root.name]
    avoid=exclusions(extended=root!=ROOT,later=root.name=='roam');buildings=landmarks()
    base=np.load(WORLD/'stations.npz')
    q=base['xyz'];mode=base['modes']
    rng=np.random.default_rng(seed)
    cells=[];rows=[]
    with walking_mesh()as walk,road_nav()as ride:
        meshes=((2,walk,'walk'),(1,ride,'ride'))
        if root==ROOT:
            order=[(m,mesh,label,'dense'if(i+m)%2==0 else 'open')for i in range(2*n)for m,mesh,label in meshes]
        else:
            # Sparse walkable cells are the limiting stratum. Reserve those first.
            order=[(m,mesh,label,group)for group,count in (('open',16),('mixed',24),('dense',40))
                for m,mesh,label in meshes for _ in range(count//2 if root.name=='roam'else count)]
            if len(order)!=4*n:raise ValueError(n)
        for m,mesh,label,group in order:
                for attempt in range(180000 if root!=ROOT else 15000):
                    index=rng.integers(len(q))
                    if mode[index]!=m:continue
                    p=q[index].astype(float)
                    p[:2]+=rng.uniform(-.78,.78,2)
                    if p[2]<.4 or p[2]>180.:continue
                    if avoid.query(p[:2])[0]<prior:continue
                    count=buildings.query_ball_point(p[:2],93.,return_length=True)
                    if ('dense'if count>=9 else 'open'if count<=3 else 'mixed')!=group:continue
                    if any(xy(p,r)<separation for r in cells):continue
                    z=level(mesh,p,.65)
                    if z is None:continue
                    if not all(level(mesh,p+delta,.38)is not None for delta in ((.35,0,0),(-.35,0,0),(0,.35,0),(0,-.35,0))):continue
                    height=rng.uniform(1.43,1.67)
                    p[2]=z+height
                    cells.append(p)
                    rows.append(dict(kind=label,group=group,nearby=int(count),pos=p.tolist(),
                            height=float(height),yaw=float(rng.uniform(-math.pi,math.pi)),pitch=float(rng.uniform(-.22,-.03)),
                            relative=[0.]+[-j*math.pi/4+float(rng.uniform(-.05,.05))for j in range(1,8)]))
                    break
                else:raise ValueError((len(rows),m,group))
    states={}
    for q in rows:
        key=q['kind']+q['group']
        if not states.get(key):states[key]=list(rng.permutation(PROFILES))
        q.update(mode=str(states[key].pop()))
    # Capture neighbours together to avoid loading an entire country for each measurement.
    rows.sort(key=lambda r:(round(r['pos'][1]/560),r['pos'][0]))
    for i,r in enumerate(rows,1):r.update(id=f'{prefix}{i:03d}')
    spec=dict(seed=seed,revision=REV,count=len(rows),separation=separation,priorTests=prior,number=n,cases=rows)
    write(ticket,spec)
    proof=dict(seed=seed,revision=REV,count=len(rows),plan=digest(ticket),
               nearest=scale(cKDTree(np.array(cells)[:,:2]).query(np.array(cells)[:,:2],k=2)[0][:,1].min()),
               previous=scale(avoid.query(np.array(cells)[:,:2])[0].min()),
               exposures={mode:sum(r['mode']==mode for r in rows)for mode in PROFILES})
    save(root.name+'-plan',proof)
    print(proof,flush=True)
    return spec

def capture(limit=None,*,root=ROOT):
    if root.name not in ('unseen','far','roam')or root.parent!=RUNS:raise ValueError('Unexpected packet root')
    if digest(root/'plan.json')!=read(RESULTS/f'summary-{root.name}-plan.json')['plan']:raise ValueError('Plan changed')
    items=read(root/'plan.json')['cases'];received=[]
    if limit:items=items[:limit]
    for begin in range(0,len(items),4):
        chunk=items[begin:begin+4]
        with viewer()as page:
            for item in chunk:
                if shutil.disk_usage(HOME).free<15*2**30:raise RuntimeError('Free space guard')
                name=item['id'];f=root/(name+'.json')
                if f.exists():
                    row=read(f)
                    if row['source']!=item or row['digest']!=digest(f.with_suffix('.npz')):raise ValueError('Changed input')
                else:
                    load=load_area(page,item['pos'],item['mode'])
                    t=time.perf_counter();frames=[]
                    for head in item['relative']:
                        image=image_bytes(page,[*item['pos'],item['yaw']+head,item['pitch']])
                        frames.append(cv2.imencode('.jpg',decode(image),[cv2.IMWRITE_JPEG_QUALITY,96])[1])
                    row=put(item,frames,load,scale(time.perf_counter()-t),root)
                    print(name,load['seconds'],row['seconds'],row['size'],flush=True)
                received.append({k:row[k]for k in ('id','size','digest')})
                write(root/'inputs.json',received)

def prepare(root=ROOT):
    if root.resolve()!=root.absolute():raise RuntimeError('Invalid directory')
    root.mkdir(exist_ok=True)
    if not(root/'plan.json').exists():
        if root==ROOT:plan(secrets.randbits(48))
        elif root.name=='roam':plan(secrets.randbits(48),20,root=root,separation=120,prior=105)
        else:plan(secrets.randbits(48),40,root=root,separation=125,prior=120)
if __name__=='__main__':
    root=RUNS/'roam'if '--roam'in sys.argv else RUNS/'far'if '--far'in sys.argv else ROOT
    prepare(root)
    if '--plan'not in sys.argv:capture(root=root)
