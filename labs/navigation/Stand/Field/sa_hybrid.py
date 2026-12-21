"""Warm whole-map proposals followed by joint ranking of nearby alternatives on raw bearings."""
from Field.sa_geometry import *
from Field.stereo import global_pool,broaden
from Field.ray_bank import sc
from Field.context import masked_contrast
from scipy.ndimage import gaussian_filter

def sample_window(points):
    centre=np.asarray(points)
    lo=centre.min(0);hi=centre.max(0)
    if max((hi-lo)[:2])>450:raise ValueError('Map window too large')
    return sc.Scene((lo[0]-29.,hi[0]+29.,lo[1]-29.,hi[1]+29.),REV,texture_limit=256)

def angular_inputs(sw,az=480):
    lat=np.r_[np.linspace(.238,.119,6),np.linspace(.105,-.162,23),np.linspace(-.19,-.87,19)].astype('f')
    raw,visible=polar(*sw.original,sw.pitch,az,lat,sw.focal640)
    if visible.mean()<.944:raise ValueError('Insufficient first-person panorama')
    weights=np.where((lat<.105)&(lat>-.163),1.45,np.where(lat<-.33,.39,1.)).astype('f')
    return directions(np.arange(az)*math.tau/az,lat),raw,visible,weights

def rate(pixels,depth,query):
    rays,raw,visible,w=query
    valid=(depth>1.3)&(depth<147.)&visible
    if valid.mean()<.06:return [0.]*5
    def orientations(x):
        a=gaussian_filter(x@np.array([.30,.55,.15],'f'),.73,mode=('nearest','wrap'))
        dx=np.roll(a,1,1)-np.roll(a,-1,1);dy=np.gradient(a,axis=0)
        return (dx*dx-dy*dy)/(dx*dx+dy*dy+1.)
    a=masked_contrast(pixels,valid)
    b=masked_contrast(raw,valid)
    c,d=orientations(pixels),orientations(raw)
    floor=depth*rays[:,:,2]
    base=cv2.erode(valid.astype('u1'),np.ones((3,3),'u1')).astype(bool)
    def compare(x,y,mask):
        weight=mask*w[:,None]
        return float((x*y*weight).sum()/np.sqrt((x*x*weight).sum()*(y*y*weight).sum()+.05))
    elevated=base&(floor>-.98)&(depth>10.)
    above=base&(floor>-.97)&(depth>23.)
    rawscore=compare(a,b,base)
    upright=compare(a,b,elevated)
    direction=compare(c,d,base)
    skyline=compare(a,b,above)
    return [.30*rawscore+.24*upright+.23*direction+.23*skyline,rawscore,upright,direction,skyline]

def order(scene,query,hits):
    rays=query[0]
    scores=[]
    for head in range(0,len(hits),10):
        group=hits[head:head+10]
        target=np.array([h.eye for h in group],'f')
        az=np.array([h.heading for h in group],'f')[:,None,None]
        c=np.cos(az);s=np.sin(az)
        dirs=np.empty((len(group),*rays.shape),'f')
        x,y,z=rays.transpose(2,0,1)
        dirs[:,:,:,0]=x*c-y*s
        dirs[:,:,:,1]=x*s+y*c
        dirs[:,:,:,2]=z
        origins=np.broadcast_to(target[:,None,None,:],dirs.shape)
        pix,d=scene.sample(origins.reshape(-1,3),dirs.reshape(-1,3))
        p=pix.reshape(dirs.shape).astype('f')
        for h,pixel,depth in zip(group,p,d.reshape(dirs.shape[:-1])):
            scores.append((h,rate(pixel,depth,query)))
    return sorted(scores,key=lambda value:-value[1][0])

def clusters(hits,radius=176.,limit=22):
    # Votes from separated places must not force construction of a world-sized mesh.
    todo=list(hits[:60])
    while todo:
        anchor=todo[0]
        group=[h for h in todo if xy(h.eye,anchor.eye)<=radius]
        todo=[h for h in todo if xy(h.eye,anchor.eye)>radius]
        yield group[:limit]

def distinct(score,ordered,hold,area,test):
    if not hold or not accepted_model(test,area):return False
    all_pixels=hold['all'];above=hold['above'];fresh=hold['check']
    return bool(len(ordered)>=2 and score[0]==ordered[0][1][0] and score[0]>.56
        and score[0]-ordered[1][1][0]>.065 and area['total']>.70
        and fresh['accepted']and fresh['views']>=4 and np.linalg.norm(fresh['shift'][:3])<.038
        and all_pixels['ratio']>.945 and all_pixels['agree']>1350 and all_pixels['spread']>=10
        and above['agree']>=95 and above['ratio']>.8 and above['spread']>=3)

def investigate(sw,hits,budget=4.,inspect=2):
    tic=time.perf_counter();query=angular_inputs(sw)
    log=[];attempts=[];fix=None;room=None
    for group in clusters(hits):
        if time.perf_counter()-tic>budget-.65:break
        load=time.perf_counter()
        scene=sample_window([h.eye for h in group])
        ready=time.perf_counter()
        ordered=order(scene,query,group)
        rows=[dict(eye=h.eye,yaw=h.heading,scores=np.round(score,4).tolist(),rank=h.score)for h,score in ordered]
        log.append(dict(load=scale(ready-load),secs=scale(time.perf_counter()-ready),items=rows))
        for h,score in ordered[:inspect]:
            if time.perf_counter()-tic>budget-.35:break
            candidate=converge(scene,sw,h)
            last=candidate['checks'][-1]
            hold={};area={}
            # A high-resolution fit slightly above the pixel threshold is never accepted directly.
            # Reproject the final pose at the verification resolution and require held-out pixels as well.
            retry=bool(candidate['accepted']and last and last['ratio']>.91 and .40<last['residual']<.55 and last['inliers']>900)
            if retry:
                audit,_=level(scene,sw,np.array(candidate['eye']),candidate['heading'],candidate['pitch'],indices(sw),448)
                candidate['checks'].append(audit);last=audit
            if candidate['accepted']and trusted(last):
                area=agreement(scene,candidate,sw)
                if retry or not accepted_model(candidate,area)or len(group)>4:
                    hold=independent_test(scene,sw,candidate)
            distinctive=distinct(score,ordered,hold,area,candidate)
            yes=bool(area and (hold.get('passed',False)or distinctive or (accepted_model(candidate,area)and len(group)<=4 and not retry)))
            attempts.append(dict(kind='horizon',test=candidate,accept=yes,distinctive=distinctive,hold=hold,context=area,
                initial=dict(eye=h.eye,heading=h.heading,score=h.score)))
            if yes:
                fix={k:candidate[k]for k in ('eye','heading','pitch')}
                room=scene
                break
        if fix:break
        del scene
    return fix,room,dict(attempts=attempts,accepted=bool(fix),fix=fix,ordered=log,check=scale(time.perf_counter()-tic))

def global_hybrid(bank,sw,budget=5.8):
    tic=time.perf_counter()
    first,record,extra=global_pool(bank,sw)
    hypotheses,metrics=broaden(bank,sw,record,extra)
    queue=hypotheses[:40]+first[:15]
    ranked=scale(time.perf_counter()-tic)
    pose,scene,res=investigate(sw,queue,budget-ranked)
    res.update(rank=ranked,second=metrics,elapsed=scale(time.perf_counter()-tic))
    return pose,scene,res
