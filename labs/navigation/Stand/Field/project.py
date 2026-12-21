"""Candidate refinement by projecting distributed map samples into the entire observed sphere.
This is a proposal, not a proof. Geometry is checked again on independent image points.
"""
from Field.context import *
from Field.validation import calibrate,data
from Field.util_inputs import BATCH,packets
from scipy.ndimage import maximum_filter
AZIMUTH=896;W=AZIMUTH/math.tau;BH=88
LAT=np.arange(BH,-BH-1,-1)/W

def reference_cloud(scene,hit,scale=1.):
    rays=directions(hit.heading+np.arange(AZIMUTH)/W,LAT)
    eye=np.array(hit.eye)
    rgb,dep=scene.sample(np.broadcast_to(eye,(rays.size//3,3)),rays.reshape(-1,3))
    shape=rays.shape[:2];dep=dep.reshape(shape)
    hp=highpass(rgb.reshape(*shape,3).astype('f'))
    stable=(cv2.dilate(dep,None)-cv2.erode(dep,None))<dep*.18
    above=dep*rays[:,:,2]>-.9
    # Keep several elevations, objects, and ground-level markings. Limit repeated textures per sector.
    weight=np.where(above,1.,.51)*np.where(dep>=16.,1.,.61)
    q=np.clip(abs(hp),0,1.8)*weight*stable*(dep>5.5)*(dep<125.)
    q[:4]=0;q[-4:]=0
    peak=(q>=maximum_filter(q,(4,4)))&(q>.13)
    blocks=[]
    for b in range(32):
        item=peak[:,b*28:(b+1)*28]
        u,v=np.where(item);v+=28*b
        where=np.argsort(-q[u,v])[:36]
        if len(where):blocks.append((u[where],v[where]))
    if not blocks:return
    i,j=(np.concatenate(v)for v in zip(*blocks))
    if len(i)<80:return
    points=rays[i,j]*dep[i,j,None]
    signs=np.clip(hp[i,j],-1.6,1.6).astype('f')
    w=(weight[i,j]**.58).astype('f')
    return points,signs,w

def sensor(sweep):
    rgb,ok=polar(sweep.images,sweep.angles,sweep.pitch,AZIMUTH,LAT)
    hp=highpass(rgb)*ok
    return np.ascontiguousarray(np.clip(hp,-1.7,1.7),'f')

def estimate_floor(scene,points,height):
    down=np.zeros_like(points,dtype='f');down[:,2]=-1.
    _,dep=scene.sample(points.astype('f'),down)
    delta=height-dep
    return np.where((dep>1.)&(dep<2.8),delta,0)

def correlate(cloud,live,delta,yaws,heading):
    pts,m,w=cloud
    n=len(m)
    result=[]
    c=m*w
    base=(w*m*m).sum()
    # Do not let a large number of samples from the same wall swamp all other bearings.
    for block in range(0,len(delta),48):
        part=delta[block:block+48].astype('f')
        x,y,z=(pts[:,i]-part[:,i:i+1]for i in range(3))
        yaw=(np.arctan2(y,x)-np.float32(heading))*W
        v=BH-np.arctan2(z,np.sqrt(x*x+y*y))*W
        valid=(v>1)&(v<BH*2-1)
        u=(yaw[:,None,:]-np.asarray(yaws,dtype='f')[None,:,None]*np.float32(W)).astype('f')
        shape=u.shape
        u=u.reshape(-1,n)
        t=np.ascontiguousarray(np.broadcast_to(v[:,None,:],shape).reshape(-1,n),dtype='f')
        obs=cv2.remap(live,u,t,cv2.INTER_LINEAR,borderMode=cv2.BORDER_WRAP).reshape(shape)
        obs*=valid[:,None,:]
        cross=np.einsum('ijk,k->ij',obs,c)
        norm=np.einsum('ijk,ijk,k->ij',obs,obs,w)
        result.append(cross/np.sqrt((norm+.06*n)*base+.01))
    return np.concatenate(result)

def slide(scene,hit,sweep,window=5.0,*,floating=False):
    t=time.perf_counter()
    cloud=reference_cloud(scene,hit)
    if not cloud:return hit,dict(error='empty',seconds=scale(time.perf_counter()-t))
    image=sensor(sweep)
    origin=np.asarray(hit.eye,dtype='f')
    _,d=scene.sample(origin.reshape(1,3),np.array([[0,0,-1]],dtype='f'))
    height=d[0]if 1.15<d[0]<2.55 else 1.65
    best=None;rounds=[]
    seeds=[np.zeros(4)]
    for level,(r,gap,angular,yaw_width)in enumerate([(window,.6,.0105,.075),(.62,.155,.004,.014),(.17,.057,.002,.006)]):
        steps=int(round(r/gap));grid=np.arange(-steps,steps+1,dtype='f')*gap
        x,y=np.meshgrid(grid,grid)
        offsets=np.column_stack([x.ravel(),y.ravel(),np.zeros(x.size)])
        count=int(round(yaw_width/angular))
        angles=np.arange(-count,count+1)*angular
        top=[]
        if floating and level==1:
            # Keep the actual retrieval result even if the best fixed-height response was shifted.
            if all(np.linalg.norm(seed[:2])>.25 for seed in seeds):seeds.append(np.zeros(4))
        for seed in seeds:
            offsets2=offsets+seed[:3]
            floor=estimate_floor(scene,origin+offsets2,height)+seed[2]
            offsets2[:,2]=floor
            if floating and level:
                # The eye-to-ground distance is unknown. A single fixed height
                # can trade vertical motion for horizontal displacement on a sloped road.
                if level==1:z=floor[:,None]+np.arange(-2,3)[None,:]*.107
                else:z=np.full((len(floor),1),seed[2])+np.arange(-2,3)[None,:]*.037
                offsets2=np.repeat(offsets2,z.shape[1],axis=0)
                offsets2[:,2]=z.ravel()
            shift=angles+seed[3]
            corr=correlate(cloud,image,offsets2,shift,hit.heading)
            order=np.argsort(-corr.ravel())[:72 if floating else 32]
            for k in order:
                i,j=divmod(k,corr.shape[1])
                top.append((float(corr[i,j]),np.r_[offsets2[i],shift[j]]))
        top.sort(key=lambda t:-t[0]);best=top[0]
        seeds=[]
        for score,a in top:
            if all(np.linalg.norm(a[:2]-candidate[:2])>r*.22 for candidate in seeds):seeds.append(a)
            if len(seeds)>=4-level:break
        rounds.append((scale(best[0]),np.round(best[1],5).tolist()))
    s,delta=best
    position=(origin+delta[:3]).tolist()
    h=Hit(hit.index,position,angle(hit.heading+delta[3]),hit.score)
    return h,dict(points=len(cloud[0]),correlation=scale(s),rounds=rounds,seconds=scale(time.perf_counter()-t))

def projected(scene,hit,sweep):
    h,report=slide(scene,hit,sweep)
    if report.get('correlation',-1)<.27:h=hit
    result=verify(scene,h,sweep)
    result['projection']=dict(**report,chosen=asdict(h))
    return result

def diagnostic(tag,selections,version='g3'):
    from Field.validation import labels
    from Field.finder import accepted_model
    db={r['id']:r['record']for r in read(RUNS/(version+'-'+tag+'.json'))}
    table=[]
    for key,images in data(tag):
        if key not in selections or key not in db:continue
        sweep=calibrate(images,tag)
        for j in selections[key]:
            initial=Hit(**db[key]['candidates'][j])
            scene=new_scene(initial.eye)
            trial=projected(scene,initial,sweep)
            context=agreement(scene,trial,sweep)
            accepted=accepted_model(trial,context)
            table.append(dict(id=key,rank=j+1,source=asdict(initial),test=trial,context=context,accepted=accepted))
            print(key,j+1,trial['projection'].get('correlation'),context.get('total'),accepted,trial['projection']['seconds'],flush=True)
            del scene
    write(CACHE/f'projection-{version}-{tag}.json',table)
    truth=labels(tag)
    for row in table:
        dst=truth[row['id']]['pos']
        print(row['id'],row['rank'],[round(math.dist(dst,m['eye']),3)for m in (row['source'],row['test']['projection']['chosen'],row['test'])],row['accepted'],flush=True)
if __name__=='__main__':
    diagnostic('departures',dict(D001=[0,2,6],D002=[0,1,4],D003=[1],D004=[7]))
    diagnostic('survey',dict(S057=[6],S058=[3],S069=[0,4],S072=[0,3]),'g2')
