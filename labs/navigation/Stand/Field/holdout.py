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

def exclusions():
    pts=[]
    for name in WALK+KNOWN+PAINT:
        pts.append(np.load(RUNS/(name+'.npz'))['pose'][::15,1:3])
    for name in (WORLD,WORLD/'blind-v2',WORLD/'holdout-v3'):
        pts.append([q['eye'][:2]for q in read(name/'truth.json')['cases']])
    pts.append([q['pos'][:2]for q in read(RESULTS/'summary-evidence.json')['captures']])
    return cKDTree(np.vstack(pts))

def plan(seed,n=18):
    if TICKET.exists():raise FileExistsError(TICKET)
    avoid=exclusions();buildings=landmarks()
    base=np.load(WORLD/'stations.npz')
    q=base['xyz'];mode=base['modes']
    rng=np.random.default_rng(seed)
    cells=[];rows=[]
    with walking_mesh()as walk,road_nav()as ride:
        for i in range(2*n):
            for m,mesh,label in ((2,walk,'walk'),(1,ride,'ride')):
                dense=(i+m)%2==0
                for attempt in range(15000):
                    index=rng.integers(len(q))
                    if mode[index]!=m:continue
                    p=q[index].astype(float)
                    p[:2]+=rng.uniform(-.78,.78,2)
                    if p[2]<.4 or p[2]>180.:continue
                    if avoid.query(p[:2])[0]<120.:continue
                    if any(xy(p,r)<195. for r in cells):continue
                    count=buildings.query_ball_point(p[:2],93.,return_length=True)
                    if (dense and count<9)or (not dense and count>3):continue
                    z=level(mesh,p,.65)
                    if z is None:continue
                    if not all(level(mesh,p+delta,.38)is not None for delta in ((.35,0,0),(-.35,0,0),(0,.35,0),(0,-.35,0))):continue
                    height=rng.uniform(1.43,1.67)
                    p[2]=z+height
                    cells.append(p)
                    rows.append(dict(kind=label,group='dense'if dense else 'open',nearby=int(count),pos=p.tolist(),
                            height=float(height),yaw=float(rng.uniform(-math.pi,math.pi)),pitch=float(rng.uniform(-.22,-.03)),
                            relative=[0.]+[-j*math.pi/4+float(rng.uniform(-.05,.05))for j in range(1,8)]))
                    break
                else:raise ValueError((len(rows),m,dense))
    states={}
    for q in rows:
        key=q['kind']+q['group']
        if not states.get(key):states[key]=list(rng.permutation(PROFILES))
        q.update(mode=str(states[key].pop()))
    # Capture neighbours together to avoid loading an entire country for each measurement.
    rows.sort(key=lambda r:(round(r['pos'][1]/560),r['pos'][0]))
    for i,r in enumerate(rows,1):r.update(id=f'U{i:03d}')
    spec=dict(seed=seed,revision=REV,count=len(rows),separation=195,priorTests=120,number=n,cases=rows)
    write(TICKET,spec)
    proof=dict(seed=seed,revision=REV,count=len(rows),plan=digest(TICKET),
               nearest=scale(cKDTree(np.array(cells)[:,:2]).query(np.array(cells)[:,:2],k=2)[0][:,1].min()),
               previous=scale(avoid.query(np.array(cells)[:,:2])[0].min()),
               exposures={mode:sum(r['mode']==mode for r in rows)for mode in PROFILES})
    save('unseen-plan',proof)
    print(proof,flush=True)
    return spec

def capture(limit=None):
    if digest(TICKET)!=read(RESULTS/'summary-unseen-plan.json')['plan']:raise ValueError('Plan changed')
    items=read(TICKET)['cases'];received=[]
    if limit:items=items[:limit]
    for begin in range(0,len(items),4):
        chunk=items[begin:begin+4]
        with viewer()as page:
            for item in chunk:
                if shutil.disk_usage(HOME).free<15*2**30:raise RuntimeError('Free space guard')
                name=item['id'];f=ROOT/(name+'.json')
                if f.exists():
                    row=read(f)
                    if row['source']!=item or row['digest']!=digest(f.with_suffix('.npz')):raise ValueError('Changed input')
                else:
                    load=load_area(page,item['pos'],item['mode'])
                    t=time.perf_counter();frames=[]
                    for head in item['relative']:
                        image=image_bytes(page,[*item['pos'],item['yaw']+head,item['pitch']])
                        frames.append(cv2.imencode('.jpg',decode(image),[cv2.IMWRITE_JPEG_QUALITY,96])[1])
                    row=put(item,frames,load,scale(time.perf_counter()-t),ROOT)
                    print(name,load['seconds'],row['seconds'],row['size'],flush=True)
                received.append({k:row[k]for k in ('id','size','digest')})
                write(ROOT/'inputs.json',received)

def prepare():
    if ROOT.resolve()!=ROOT.absolute():raise RuntimeError('Invalid directory')
    ROOT.mkdir(exist_ok=True)
    if not TICKET.exists():plan(secrets.randbits(48))
if __name__=='__main__':
    prepare()
    if '--plan'not in sys.argv:capture()
