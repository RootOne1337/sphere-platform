"""Calibrate on older surveys only. Keep complete regions apart across train and validation."""
from Field.sa_teacher import (load,poses,TRAIN,SplitRays,WIDTH,ALT,directions,encode,raw_sweep,packet,polar,LOOK,NATIVE)
from Field import *
from contextlib import closing
import cv2,psutil

TARGET=CACHE/'teacher-visibility-v1.npz'
SPLIT={'trial':'adapt-old-a','climate':'lean-new-a'}
def legacy():
    keys=[]
    fingerprints=[]
    for group,source in SPLIT.items():
        path=RESULTS/f'summary-sa-global-{source}.json'
        study=read(path)
        if len(study['trials'])!=96:raise ValueError('Old population')
        for q in study['trials']:
            if not q['id'].startswith(group+'-'):raise ValueError('Source mismatch')
            keys.append(q['id'])
            fingerprints.append(q['packet'])
    return keys,fingerprints

def prepare():
    if TARGET.exists():raise FileExistsError(TARGET)
    rgb,codes=load()
    with np.load(TRAIN,allow_pickle=False)as data:
        keys=data['keys'].tolist()
        skip=data['skipped'].tolist()
    inputs=[];labs=[];valid=[]
    names,hashes=legacy()
    xyz=poses(names)
    for i,k in enumerate(names):
        if digest(NATIVE/(k+'-ring.npz'))!=hashes[i]:raise ValueError('Packet identity')
        try:sw,_=raw_sweep(*packet(k),1)
        except ValueError:
            skip.append(k)
            continue
        colour,ok=polar(*sw.original,sw.pitch,384,LOOK,sw.focal640)
        if ok.mean()<.975 or np.max(colour)<=1:
            skip.append(k)
            continue
        inputs.append(colour);valid.append(i)
        if i%16==0:print('ready',i,k,flush=True)
    with closing(SplitRays(threads=3))as scene:
        for i in valid:
            phases=[]
            for phase in (0.,1.):
                heading=xyz[i,3]+(np.arange(WIDTH)+phase)*math.tau/WIDTH
                ray=directions(heading,ALT).reshape(-1,3)
                centre=np.broadcast_to(np.asarray(xyz[i,:3],'f'),ray.shape)
                colour,z=scene.sample(centre,ray)
                phases.append(encode(colour,z)[0])
            labs.append(phases)
    all_keys=keys+[names[i]for i in valid]
    all_rgb=np.concatenate([rgb,np.asarray(inputs,'f')])
    all_codes=np.concatenate([codes,np.stack(labs)])
    if len(set(all_keys))!=len(all_keys):raise ValueError('Duplicate request')
    train=np.array([not k.startswith('hold-') for k in all_keys])
    ref=poses(all_keys)
    distances=np.linalg.norm(ref[train,None,:2]-ref[None,~train,:2],axis=2)
    if distances.min()<15.:raise ValueError('Spatial leakage')
    np.savez(TARGET,rgb=all_rgb,code=all_codes,keys=all_keys,skip=skip,train=train,revision=REV,initial=digest(TRAIN),
             records=[digest(RESULTS/f'summary-sa-global-{v}.json')for v in SPLIT.values()])
    save('sa-visibility-set',dict(source=digest(TARGET),size=TARGET.stat().st_size,training=int(train.sum()),
        validation=int((~train).sum()),skipped=skip,keys=all_keys,previous=digest(TRAIN),
        minimumDistance=scale(distances.min()),surveys=SPLIT,
        limits='Only completed trial and climate sweeps added to the earlier training population. Hold region remains validation. No range, factor, season or Android data.'))
    print('prepared',len(all_keys),scale(distances.min()),len(skip),digest(TARGET))

def get():
    if digest(TARGET)!=read(RESULTS/'summary-sa-visibility-set.json')['source']:raise ValueError('Changed supervision')
    with np.load(TARGET,allow_pickle=False)as f:
        names=f['keys'].tolist()
        if str(f['revision'])!=REV or str(f['initial'])!=digest(TRAIN):raise ValueError('Different map')
        if any(k.split('-')[0]not in ('pair','district','hold','offset',*SPLIT)for k in names):
            raise ValueError('Unexpected group')
        if any(a==b.startswith('hold-')for a,b in zip(f['train'],names,strict=True)):
            raise ValueError('Training and validation overlap')
        return f['rgb'],f['code'],names,f['train']

if __name__=='__main__':
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    prepare()
