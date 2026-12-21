"""Descriptor seeding and reprojection proof. The first-ranked image is only a hypothesis."""
from Field.refine import *
from dataclasses import dataclass

def features(g):
    algo=cv2.SIFT_create(nfeatures=1150,contrastThreshold=.015,nOctaveLayers=3,edgeThreshold=13)
    # Mild local equalisation makes nighttime building corners usable.
    a=cv2.createCLAHE(clipLimit=2.2,tileGridSize=(7,5)).apply(g)
    k,d=algo.detectAndCompute(a,None)
    if d is None:return [],None
    return np.array([q.pt for q in k]),np.sqrt(d/(d.sum(1,keepdims=True)+1.e-7))

def candidates(a,b):
    kp,desc=a;live,obs=b
    if desc is None or obs is None or min(len(desc),len(obs))<3:return
    m=cv2.BFMatcher(cv2.NORM_L2)
    f=m.knnMatch(desc,obs,k=2)
    rev=np.array([v.trainIdx for v in m.match(obs,desc)])
    take=[x for x,y in f if x.distance<.835*y.distance and rev[x.trainIdx]==x.queryIdx]
    if len(take)<4:return
    return kp[[x.queryIdx for x in take]],live[[x.trainIdx for x in take]]

def reference_views(images,angles,count=4,width=544):
    pairs=[]
    for j in np.floor(np.arange(min(count,len(images)))*len(images)/min(count,len(images))).astype(int):
        im=cv2.resize(gray(images[j]),(width,width*9//16),interpolation=cv2.INTER_AREA)
        pairs.append((angles[j],features(im)))
    return pairs

def seed_part(scene,eye,h,pitch,obs,index,w):
    ht=w*9//16;f=F*w/640
    rays=sc.view_rays(w,ht,f,h,pitch)
    rgb,depth=scene.sample(np.broadcast_to(eye,(ht*w,3)),rays.reshape(-1,3))
    depth=depth.reshape(ht,w)
    source=cv2.cvtColor(rgb.reshape(ht,w,3),cv2.COLOR_RGB2GRAY)
    matched=candidates(features(cv2.GaussianBlur(source,(3,3),.58)),obs)
    if matched is None:return
    src,dst=matched
    x,y=np.rint(src).astype(int).T
    z=depth[y,x];span=cv2.dilate(depth,None)-cv2.erode(depth,None)
    use=(z>1.3)&(z<126)&(span[y,x]<.22*z)&(np.linalg.norm(dst-src,axis=1)<.25*w)
    if use.sum()<3:return
    u,v=src[use].T
    step=math.cos(pitch);rise=math.sin(pitch);c=math.cos(h);s=math.sin(h)
    fw=np.array([step*c,step*s,rise]);rt=np.array([s,-c,0])
    ray=unit(fw+rt*((u-w*.5)/f)[:,None]+np.cross(fw,rt)*((v-ht*.5)/f)[:,None])
    return rays_from_matches(ray*z[use,None],dst[use],h,pitch,w,ht,f,index)

@dataclass
class Sweep:
    images:list
    angles:list
    pitch:float
    features:list
    width:int

def observe(images,width=544,calibrated=None):
    frames,az,pitch=covered_views(images,calibrated)
    return Sweep(frames,az,pitch,reference_views(frames,az,width=width),width)

def verify(scene,hit,sweep):
    t=time.perf_counter()
    parts=[]
    for j,(relative,obs) in enumerate(sweep.features):
        part=seed_part(scene,hit.eye,hit.heading+relative,sweep.pitch,obs,j,sweep.width)
        if part is not None:parts.append(part)
    result=fit(parts,nearest=5.,robust=True)
    seed=scale(time.perf_counter()-t)
    revised=hit;pitch=sweep.pitch
    if result and result['inliers']>=18 and result['ratio']>.26 and result['views']>=1:
        x,y,z,yaw,tilt=result['shift']
        if math.hypot(x,y)<5 and abs(z)<.7 and abs(tilt)<.033 and abs(yaw)<.20:
            revised=Hit(hit.index,(np.asarray(hit.eye)+[x,y,z]).tolist(),angle(hit.heading+yaw),hit.score)
            pitch+=tilt
    detail=refine(scene,revised,sweep.images,sweep.angles,pitch)
    # The independent optical verification must converge, including multi-view evidence.
    score=detail['checks'][-1]
    if score is None or score['ratio']<.62 or score['views']<3 or score['inliers']<105:
        detail.update(accepted=False)
    return dict(**detail,seed=result,seedSec=seed,total=scale(time.perf_counter()-t))

def benchmark(tag,root,ids,method=verify,label='sift'):
    pred=read(RUNS/(tag+'.json'))
    inputs={q['id']:q for q in read(root/'queries.json')}
    rows=[]
    for query in pred['queries']:
        name=query['id']
        if ids and name not in ids:continue
        row=dict(id=name)
        rows.append(row)
        if not query['hits']:continue
        hit=Hit(**query['hits'][0])
        tick=time.perf_counter()
        images=read_frames([root/p['path']for p in inputs[name]['frames']])
        sweep=observe(images)
        scene=new_scene(hit.eye)
        data=method(scene,hit,sweep)
        del scene
        row.update(hit=asdict(hit),attempt=data,seconds=scale(time.perf_counter()-tick))
        r=data['seed'];f=data['checks'][-1]
        print(name,data['accepted'],row['seconds'],(r['pairs'],r['inliers'],r['ratio'],r['shift'][:3])if r else None,
              'flow',(f['inliers'],f['ratio'])if f else None,flush=True)
        write(RUNS/(label+'-'+tag+'.json'),rows)
    truth={r['id']:r for r in read(root/'truth.json')['cases']}
    for row in rows:
        gt=truth[row['id']]
        if 'attempt' not in row:continue
        q=row['attempt'];initial=row['hit']['eye']
        print(row['id'],q['accepted'],scale(math.dist(gt['eye'],initial)),scale(math.dist(gt['eye'],q['eye'])),scale(math.degrees(angle(gt['yaw']-q['heading']))))

if __name__=='__main__':benchmark('q4-classic',WORLD,sys.argv[1:])
