"""Independent Full HD sweeps along trial corridors. Keep only the input tensor until the experiment is sealed."""
from Field.sim_cases import *
from scipy.spatial import cKDTree
import random

CAPTURE=RUNS/'sweeps'
PROFILES=('day','fog','night','mobile-slot')
ROUTES=('quarter-material','open-steppe-10','open-lake-10','dock-0','dock-1','dock-6')
def locations(seed=109037):
    rng=random.Random(seed)
    locations=[]
    for route in ROUTES:
        trace=np.load(RUNS/(route+'.npz'))['pose']
        length=trace[-1,7]
        end=.49 if 'steppe' in route or 'quarter' in route else .985
        for j in range(3):
            s=0. if j==0 else length*end*rng.uniform((j-1)*.43+.17,j*.45+.06)
            k=int(np.argmin(abs(trace[:,7]-s)))
            q=trace[k]
            pos=q[1:4].copy()
            pos[2]+=1.55 if 'dock'not in route else 1.53
            locations.append(dict(route=route,index=k,point=j,pos=pos.tolist(),yaw=rng.uniform(-math.pi,math.pi),
                                  pitch=rng.uniform(-.205,-.015)))
    return locations

def capture():
    if CAPTURE.is_symlink():raise ValueError('Unsafe folder')
    CAPTURE.mkdir(exist_ok=True)
    truth=[];inputs=[]
    items=locations()
    for block in range(0,len(items),4):
        todo=items[block:block+4]
        with viewer() as p:
            for j,item in enumerate(todo,block):
                for i,climate in enumerate(PROFILES):
                    name=f'S{4*j+i+1:03d}'
                    file=CAPTURE/(name+'.npz')
                    report=CAPTURE/(name+'.json')
                    record=dict(id=name,**item,mode=climate)
                    if file.exists()and report.exists():
                        old=read(report)
                        if old['case']!=record or old['digest']!=digest(file):raise ValueError('Conflicting input')
                        row=old
                    else:
                        t=time.perf_counter()
                        load=load_area(p,item['pos'],climate)
                        captured=time.perf_counter()
                        frames=[];hashes=[]
                        for data in views(p,item['pos'],item['yaw'],item['pitch']):
                            hashes.append(hashlib.sha256(data).hexdigest())
                            frames.append(cv2.imencode('.jpg',decode(data),[cv2.IMWRITE_JPEG_QUALITY,96])[1])
                        elapsed=time.perf_counter()-captured
                        if load['detailRadius']!=960 or load['anisotropy']<8 or len(set(hashes))<8:
                            raise ValueError('Incomplete survey')
                        np.savez(file,*frames)
                        row=dict(case=record,load=load,seconds=scale(elapsed),hashes=hashes,digest=digest(file),size=file.stat().st_size)
                        write(report,row)
                        print(name,climate,load['models'],load['seconds'],row['seconds'],row['size'],flush=True)
                    truth.append(record)
                    inputs.append(dict(id=name,digest=row['digest'],size=row['size']))
                write(CAPTURE/'truth.json',truth)
                write(CAPTURE/'inputs.json',inputs)

def get_images(key):
    if not key.startswith('S') or not key[1:].isdigit():raise ValueError(key)
    with np.load(CAPTURE/(key+'.npz'))as batch:return [cv2.imdecode(batch[q],1) for q in batch.files]

def test(ids,tag='survey',func=locate):
    engine=Packed()
    results=[]
    for item in read(CAPTURE/'inputs.json'):
        name=item['id']
        if ids and name not in ids:continue
        if digest(CAPTURE/(name+'.npz'))!=item['digest']:raise ValueError('Input changed')
        result=func(engine,get_images(name))
        row=dict(**result,id=name)
        results.append(row)
        print(name,row.get('total'),row.get('attempt',{}).get('accepted'),flush=True)
        write(RUNS/(tag+'.json'),results)
    truth={r['id']:r for r in read(CAPTURE/'truth.json')}
    score=[grade(v,truth[v['id']])for v in results]
    write(RUNS/(tag+'-score.json'),score)
    print('hits',sum(q['rank']==1 for q in score),sum(q['accepted'] for q in score),
          sum(q['accepted'] and q['final']>2. for q in score))
    return score
if __name__=='__main__':
    if '--capture'in sys.argv:capture()
    else:test(sys.argv[1:])
