"""Independent whole-horizon evidence. Optical inlier counts alone can favour a repeated object."""
from Field.anchors import *
from Field.bundle import canonical,select
from Field.render import *
from scipy.ndimage import gaussian_filter

def directions(a,b):
    x,y=np.meshgrid(a,b)
    return np.stack((np.cos(y)*np.cos(x),np.cos(y)*np.sin(x),np.sin(y)),2).astype('f')

def highpass(pixels):
    raw=(pixels@np.array([.30,.55,.15],dtype='f'))
    low=gaussian_filter(raw,3.,mode=('nearest','wrap'))
    residual=gaussian_filter(raw,.66,mode=('nearest','wrap'))-low
    return residual/np.sqrt(gaussian_filter(residual*residual,3.8,mode=('nearest','wrap'))+4.0)

def correlation(x,y,mask):
    if mask.sum()<50:return None
    a=x[mask];b=y[mask]
    return float((a@b)/(np.linalg.norm(a)*np.linalg.norm(b)+1.e-7))

def masked_contrast(pixels,valid):
    weight=valid.astype('f')
    raw=pixels@np.array([.30,.55,.15],dtype='f')
    def average(data,sigma):
        x=gaussian_filter(data*weight,sigma,mode=('nearest','wrap'))
        y=gaussian_filter(weight,sigma,mode=('nearest','wrap'))
        return x/y.clip(.01)
    residual=average(raw,.66)-average(raw,3.)
    return residual/np.sqrt(average(residual*residual,3.8)+4.)

def agreement(scene,pose,sweep,bins=16,masked=True):
    t=time.perf_counter();az=784;rows=144
    chosen=pose['heading']
    angles=chosen+np.arange(az)*math.tau/az
    latitude=np.linspace(.56,-.63,rows)
    rays=directions(angles,latitude)
    org=np.broadcast_to(pose['eye'],(az*rows,3))
    pix,dist=scene.sample(org,rays.reshape(-1,3))
    depth=dist.reshape(rows,az)
    ref=pix.reshape(rows,az,3).astype('f')
    sensed,visible=polar(sweep.images,sweep.angles,pose['pitch'],az,latitude)
    # Omit invalid sky, depth discontinuities at the range limit, and non-observed sectors.
    valid=(depth>1.6)&(depth<141.)&visible
    if masked:
        z=masked_contrast(ref,valid);y=masked_contrast(sensed,valid)
    else:
        ref[~valid]=0.
        z=highpass(ref);y=highpass(sensed)
    edge=cv2.erode(valid.astype('u1'),np.ones((5,5),'u1')).astype(bool)
    data=np.abs(z)>.17
    keep=edge&data
    width=az//bins
    local=[];counts=[];far=[];near=[]
    for i in range(bins):
        block=np.s_[:,i*width:(i+1)*width]
        match=keep[block]
        counts.append(int(match.sum()))
        local.append(correlation(z[block],y[block],match))
        far.append(correlation(z[block],y[block],match&(depth[block]>20)))
        near.append(correlation(z[block],y[block],match&(depth[block]<=20)))
    usable=[c for c in local if c is not None]
    def corr(index):
        v=correlation(z,y,keep&index)
        return None if v is None else scale(v)
    # Separate objects above road level from a repeating ground texture. No label is read.
    dz=depth*rays[:,:,2]
    middle=(dz>-.70)&(depth<88.)
    strata=[middle,(depth>=22.)&(dz>-.85),(depth>=11.)&(dz>-.9),dz<-.90]
    witnesses=[]
    for band in strata:
        votes=[]
        for i in range(bins):
            block=np.s_[:,i*width:(i+1)*width]
            use=(keep[block]&band[block])
            if use.sum()<84:continue
            c=correlation(z[block],y[block],use)
            if c is not None:votes.append(c)
        witnesses.append(dict(total=corr(band),pixels=int((keep&band).sum()),votes=len(votes),
                              confirmed=sum(x>.34 for x in votes),strong=sum(x>.55 for x in votes)))
    # Horizontally distinct visual features are especially useful for evaluating long surfaces.
    return dict(total=corr(valid),range=[corr(depth<7),corr((depth>=7)&(depth<22)),corr(depth>=22)],
                sectors=[scale(x) if x is not None else None for x in local],
                counts=counts,pixels=int(keep.sum()),p10=scale(np.quantile(usable,.1))if usable else None,
                views=len(usable),positive=sum(v>.25 for v in usable),strong=sum(v>.55 for v in usable),
                witnesses=witnesses,seconds=scale(time.perf_counter()-t))

def archived_sweep(q):
    images,a,info=select(int(q['id'][1:]),10 if q['seconds']<10 else 22)
    d=q['calibration']
    images,heads,pitch=canonical(images,np.radians(d['angles']),np.array(d['pitch']),d['focal'])
    return observe(images,calibrated=(heads,pitch))

def examples(tag,root):
    pred=read(RUNS/f'seed1-q4-{tag}.json')
    data={q['id']:q for q in read(root/'queries.json')}
    for r in pred:
        if 'attempt'not in r:continue
        attempt=r['attempt'];last=attempt['checks'][-1]
        if not last or last['ratio']<.18:continue
        frames=read_frames([root/p['path']for p in data[r['id']]['frames']])
        yield tag+'-'+r['id'],attempt,observe(frames)

def clients():
    for path in sorted(RUNS.glob('bundle-*.json')):
        q=read(path)
        if 'attempt'not in q:continue
        yield path.stem,q['attempt'],archived_sweep(q)

def test():
    from itertools import chain
    result=[]
    for name,q,sweep in chain(clients(),examples('classic',WORLD),examples('blind-v2',WORLD/'blind-v2')):
        scene=new_scene(q['eye'])
        row=agreement(scene,q,sweep)
        print(name,q['accepted'],row['total'],row['range'],row['p10'],row['positive'],row['strong'],flush=True)
        result.append(dict(id=name,**row));del scene
        write(RUNS/'surroundings.json',result)
if __name__=='__main__':test()
