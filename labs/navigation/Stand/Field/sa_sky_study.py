"""Calibration only. Compare angular filters with distractors at the same map scale."""
from Field.sa_dense import *
from Field.sa_split_index import Overlay
from Field.sa_sensors import poses
from Field.sa_sweep import packet,NATIVE
from Field.sa_wide import raw_sweep
from scipy.spatial import cKDTree
from scipy import fft
import cv2,psutil

SUBSET=CACHE/'sky-subset.npz'
def sample():
    cases=read(RESULTS/'summary-sa-post-real96-a.json')['cases']
    names=[c['id']for c in cases]
    target=poses(names)
    queries=[]
    for name in names:
        sw,_=raw_sweep(*packet(name),1)
        rgb,ok=polar(*sw.original,sw.pitch,384,LOOK,sw.focal640)
        if ok.mean()<.975:raise ValueError(name)
        queries.append(rgb)
    eyes,key=origin()
    tree=cKDTree(eyes)
    local=tree.query(target[:,:3],k=48)[1]
    seeds=np.random.default_rng(10863).choice(len(eyes),12500,replace=False)
    sel=np.unique(np.r_[seeds,local.ravel()])
    xyz=eyes[sel]
    data=np.memmap(STORE,dtype='u1',mode='r',shape=(len(eyes),STEP))[sel]
    overlay=Overlay()
    v,i,j=np.intersect1d(sel,overlay.ids,return_indices=True)
    data[i]=overlay.rows[j]
    np.savez(SUBSET,code=data,xyz=xyz,queries=np.stack(queries),keys=names,targets=target,
             revision=REV,patch=read(CACHE/'split-delta-v2.json')['sha256'])
    print('sample',len(xyz),len(v),flush=True)

def get():
    with np.load(SUBSET,allow_pickle=False)as f:
        if str(f['revision'])!=REV or str(f['patch'])!=read(CACHE/'split-delta-v2.json')['sha256']:raise ValueError('Different map')
        return f['code'],f['xyz'],f['queries'],f['keys'].tolist(),f['targets']

def compare(a,b,xyz,target):
    # Circular correlation including both between-pixel phases.
    near=np.linalg.norm(target[:,None,:3]-xyz[None,:,:],axis=2)<4.
    qr=fft.rfft(b).conj()
    ref=fft.rfft(a)
    results=[]
    w=a.shape[2]
    for i,obs in enumerate(qr):
        v=fft.irfft(np.einsum('ijk,jk->ik',ref,obs,optimize=False),axis=1,workers=2)
        col=int(np.rint(target[i,3]*w/math.tau))%w
        delta=np.abs((np.arange(w)-col+w//2)%w-w//2)
        error=delta[v.argmax(1)]
        ids=np.flatnonzero(near[i]&(error<.021*w))
        best=v[ids].max()if len(ids)else -1.
        rank=int((v.max(1)>best).sum())if best>=0 else len(v)
        results.append([rank,scale(best)])
    return results

if __name__=='__main__':
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    if not SUBSET.exists():sample()
