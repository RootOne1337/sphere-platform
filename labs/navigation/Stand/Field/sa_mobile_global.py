"""Locate an incomplete real camera sweep with the whole-map metre index only.

No test area or prior camera position may enter the search. Record candidates separately
from any evaluation. The archive index only selects the input frames in the adapter.
"""
from Field import *
from Field.sa_mobile_arc import calibrate,load,window
from Field.sa_dense import LOOK,features,selected,polar
from Field.sa_fold import Fold
from Field.sa_focus import plane,unique,LAT,MID,FINE,spaced,ring,grid
from Field.sa_axiscast import project,score_all
from Field.sa_resident import WorldRays,closing
from Field.archive import captures
from scipy.ndimage import gaussian_filter1d,distance_transform_edt
import re

def masked(sw):
    im,az=sw.original
    samples,ok=polar(im,az,sw.pitch,384,LOOK,sw.focal640)
    if ok.mean()<.255:raise ValueError('Insufficient camera span')
    lum=samples@np.array([.30,.55,.15],'f')
    # Only use boundary continuation for the convolution stencil. Every unobserved
    # bearing receives zero weight in the query, even after row-wise normalization.
    m=np.tile(ok,(1,3))
    radius=distance_transform_edt(m)[:,384:768]
    nearby=distance_transform_edt(~m,return_distances=False,return_indices=True)
    lum=lum[nearby[0,:,384:768],nearby[1,:,384:768]%384]
    conf=np.minimum(1.,radius[::2,::2].astype('f')/6.)**1.5
    def weight(q):
        mean=(q*conf).sum(1,keepdims=True)/conf.sum(1,keepdims=True).clip(1.)
        return conf*(q-mean)
    return {k:weight(q)for k,q in features(lum).items()},scale(ok.mean())

def visible(sw,n,lat):
    im,az=sw.original
    rgb,mask=polar(im,az,sw.pitch,n*3,lat,sw.focal640)
    q=gaussian_filter1d(rgb,1.12,axis=1,mode='wrap')[:,::3]
    q[~mask[:,::3]]=-1.
    return np.ascontiguousarray(q,'f')

def measure(scene,sw,pts,n,lat,span=1):
    raw=project(scene,visible(sw,n,lat),pts,n,lat,span)
    k=raw[:,:,0].argmax(1)
    hits=raw[np.arange(len(k)),k]
    rows=pts.copy()
    rows[:,3]+=(k-span)*math.tau/n
    rows[:,4]=hits[:,0]
    ids=np.argsort(-hits[:,0])
    return rows[ids],hits[ids]

def query(bank,sw,options=(('contrast',0),('relief',0)),limit=1000):
    signal,fraction=masked(sw)
    src={}
    for mode,z in options:
        s,a=bank.evaluate(signal[mode],mode,z)
        src[mode+str(z)]=selected(bank.eyes,s,a,limit)
    return src,fraction

def candidates(scene,sw,src):
    leaders=[q[:84]for q in src.values()]
    seed=plane(scene,unique(np.vstack([q[:490]for q in src.values()]),1450))
    v,e=measure(scene,sw,seed,144,LAT,2)
    anchors=np.vstack([v[:86],v[np.argsort(-e[:,3])[:42]],v[np.argsort(-e[:,5])[:42]],*leaders])
    u,t=measure(scene,sw,plane(scene,unique(anchors,380)),240,MID,1)
    top=spaced(np.vstack([u[:20],u[np.argsort(-t[:,3])[:14]],u[np.argsort(-t[:,5])[:12]],
               *[p[:4]for p in src.values()]]),34,.65)
    fine=plane(scene,grid(top,ring(.342,True)))
    last,a=measure(scene,sw,fine,320,FINE[::2],1)
    mix=np.stack([last[np.argsort(-a[:,j])[:35]]for j in [0,3,5]],1)
    return spaced(np.vstack([mix.reshape(-1,6),u[:36]]),44,.46,3.)

def captureset(tag,duration=5.8,opening=False):
    if not re.fullmatch('[a-z0-9-]+',tag):raise ValueError(tag)
    dest=CACHE/('mobile-sweep-'+tag+'.json')
    if dest.exists():raise FileExistsError(dest)
    rows=[]
    for j in range(len(captures())):
        picks=window(j,duration,opening)
        item=dict(index=j)
        if picks:
            images,coarse,origin=load(j,picks)
            item.update(origin=origin,coarse=coarse.tolist())
            try:sw,cal=calibrate(images,coarse)
            except ValueError as ex:item.update(reason=str(ex))
            else:
                item.update(calibration=cal,pitch=sw.pitch,angles=sw.angles.tolist(),focal=sw.focal640)
                print(j,cal['coverage'],cal['seconds'],flush=True)
        else:item.update(reason='Short arc')
        rows.append(item)
    write(dest,dict(version=tag,duration=duration,opening=opening,cases=rows))

def restore(item):
    rows=[dict(i=i,t=t)for i,t in zip(item['origin']['frames'],item['origin']['times'])]
    images,_,source=load(item['index'],[dict(r,yaw=0)for r in rows])
    if source!=item['origin']:raise ValueError('Source changed')
    sw,cal=calibrate(images,np.asarray(item['coarse']),fast=item['calibration'].get('method')=='orb-angular')
    sw.pitchByFrame=np.asarray(cal['pitch'])
    sw.client=images
    return sw,cal

def locate(scene,bank,sw,cal,span):
    from Field.sa_arc_proof import seek
    tick=time.perf_counter()
    groups,fraction=query(bank,sw)
    timing=scale(time.perf_counter()-tick)
    refined=candidates(scene,sw,groups)
    finish=scale(time.perf_counter()-tick)
    record=dict(calibration=cal['seconds'],query=timing,rank=finish,
                duration=span,coverage=fraction,leading=refined.tolist())
    proof=seek(scene,sw,sw.client,refined[:3],budget=.85)
    if not proof['accepted']:
        from Field.sa_streetscan import trace
        start=time.perf_counter()
        strips=trace(scene,sw,groups,measure)
        extra=time.perf_counter()-start
        record.update(strips=np.asarray(strips).tolist(),stripSeconds=scale(extra),
                      rank=scale(finish+extra))
        second=np.vstack([strips,refined[3:]])if len(strips)else refined[3:]
        more=seek(scene,sw,sw.client,second,budget=2.05)
        for attempt in more['attempts']:
            attempt['stage']='line'if attempt['rank']<=len(strips)else 'next'
        more.update(attempts=proof['attempts']+more['attempts'],seen=proof['seen']+more['seen'],
                    elapsed=scale(proof['elapsed']+more['elapsed']))
        proof=more
    record['proof']=proof
    record['total']=scale(cal['seconds']+time.perf_counter()-tick+record['duration'])
    return record,groups

def batch(scene,bank,init,tag,version):
    if not all(re.fullmatch('[a-z0-9-]+',q)for q in (tag,version)):raise ValueError('Invalid id')
    src=CACHE/('mobile-sweep-'+tag+'.json')
    dest=CACHE/('mobile-answers-'+version+'.json')
    if dest.exists():raise FileExistsError(dest)
    data=read(src)
    records=[]
    for item in data['cases']:
        if 'calibration'not in item:continue
        sw,cal=restore(item)
        record,groups=locate(scene,bank,sw,cal,item['origin']['span'])
        record['index']=item['index']
        records.append(record)
        print(record['index'],record['query'],record['rank'],record['coverage'],np.round(record['leading'][0][:5],3).tolist(),record['total'],record['proof']['fix'],flush=True)
        np.savez(CACHE/f"mobile-votes-{version}-{item['index']:02d}.npz",**groups)
    write(dest,dict(query=digest(src),version=version,init=init,records=records))

def examine(tag,version):
    jobs=tag.split(',')
    started=time.perf_counter()
    bank=Fold()
    noise=np.random.default_rng(202612).normal(size=(16,192)).astype('f')
    bank.evaluate(noise)
    with closing(WorldRays())as scene:
        from Field.sa_twins import twins
        from Field.sa_solids import volumes
        volumes();twins()
        score_all(np.zeros((1,5,8,3),'f'),np.ones((1,5,8),'f'),np.zeros((5,8,3),'f'),LAT[:5],1)
        init=scale(time.perf_counter()-started)
        for name in jobs:batch(scene,bank,init,name,version if len(jobs)==1 else name+'-'+version)

if __name__=='__main__':
    if sys.argv[1]=='capture':captureset(sys.argv[2],float(sys.argv[3]),'--opening'in sys.argv)
    elif sys.argv[1]=='search':examine(sys.argv[2],sys.argv[3])
    else:raise ValueError('capture or search')
