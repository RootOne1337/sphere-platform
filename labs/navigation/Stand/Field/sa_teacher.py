"""Supervised calibration on old, disjoint sweeps. No held-out camera label enters the feature extractor."""
from Field.sa_sky_study import *
from Field.sa_split_mesh import closing,SplitRays
from Field.sa_sensors import dev
from Field.sa_skyline import reference
from Field.sa_contrast import signals,indexed

TRAIN=CACHE/'teacher-rays-v1.npz'

def training_names():
    return [f'pair-{c}-{i:02d}'for c in 'abcd'for i in range(24)]+dev()

def prepare():
    keys=training_names()
    if TRAIN.exists():raise FileExistsError(TRAIN)
    target=poses(keys)
    inputs=[];labs=[];valid=[];skipped=[]
    for i,k in enumerate(keys):
        try:sw,_=raw_sweep(*packet(k),1)
        except ValueError as ex:
            print('not calibrated',k,str(ex),flush=True)
            skipped.append(k)
            continue
        rgb,ok=polar(*sw.original,sw.pitch,384,LOOK,sw.focal640)
        if ok.mean()<.975:
            skipped.append(k)
            continue
        inputs.append(rgb)
        valid.append(i)
        if i%20==0:print('prepared',i,flush=True)
    # Supervision uses the map itself, at calibrated headings. Two phases
    # keep the sampling convention aligned with the GPU bank of 96 bearings.
    target=target[valid]
    keys=[keys[i]for i in valid]
    if len(keys)<132:raise ValueError('Insufficient calibration')
    with closing(SplitRays(threads=4))as scene:
        for i,k in enumerate(keys):
            coords=[]
            for phase in (0.,1.):
                heading=target[i,3]+(np.arange(WIDTH)+phase)*math.tau/WIDTH
                ray=directions(heading,ALT).reshape(-1,3)
                centre=np.broadcast_to(np.asarray(target[i,:3],'f'),ray.shape)
                rgb,z=scene.sample(centre,ray)
                coords.append(encode(rgb,z)[0])
            labs.append(coords)
    np.savez(TRAIN,rgb=np.stack(inputs).astype('f'),code=np.stack(labs),keys=keys,skipped=skipped,
             revision=REV,patch=read(CACHE/'split-delta-v2.json')['sha256'])
    print('training',len(keys),TRAIN.stat().st_size,digest(TRAIN))

def load():
    with np.load(TRAIN,allow_pickle=False)as f:
        if str(f['revision'])!=REV or str(f['patch'])!=read(CACHE/'split-delta-v2.json')['sha256']:raise ValueError('Map mismatch')
        if sorted(f['keys'].tolist()+f['skipped'].tolist())!=sorted(training_names()):raise ValueError('Different calibration set')
        return f['rgb'],f['code']

def labels(codes):
    img=np.exp(decode(codes))-12.
    result=[]
    lattice=np.repeat(np.repeat(img,2,axis=1),2,axis=2)
    for key,v in signals(lattice,1,width=192,rows=16,mode=0):
        if key in ('contrast','relief'):
            a=indexed(v,0,np.ones(16,'f'))
            result.append((a[:,:,::2]+a[:,:,1::2])*.5)
    edge,_=reference(codes)
    return [v/np.maximum(np.linalg.norm(v,axis=(1,2),keepdims=True),.001)for v in [*result,edge]]

if __name__=='__main__':
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    prepare()
