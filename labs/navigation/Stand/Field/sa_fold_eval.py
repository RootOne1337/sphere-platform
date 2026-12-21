"""Compare compact physical layouts against identical development confusers.
Refit neither feature weights nor offsets inside the evaluation. Inspect ordinal ranks only.
"""
from Field.sa_dense_test import ref_features
from Field.sa_dense import *
from Field.sa_signature import HARD
from Field.sa_seeds import cache
from Field.sa_wide import NATIVE,packet,raw_sweep
from scipy import fft
from scipy.spatial import cKDTree

def pool(name):
    with np.load(cache('mt1',name))as d:
        return np.unique(np.concatenate([d[k][:1350,5].astype(int)for k in d.files[:-2]]))
def collect():
    v,meta=origin()
    tree=cKDTree(v)
    truth=[]
    for name in HARD:
        p=next(r for r in read(NATIVE/f'{name}-truth.json')['skeleton']if r[0]>=0)
        truth.append([*p[13:16],math.atan2(p[17],p[16])])
    truth=np.array(truth)
    near=tree.query(truth[:,:3],k=24)[1]
    bank=np.memmap(STORE,dtype='u1',mode='r',shape=(len(v),STEP))
    for k,name in enumerate(HARD):
        ids=np.unique(np.r_[near[k],pool(name)])
        pixels=bank[ids]
        d=np.linalg.norm(v[ids]-truth[k,:3],axis=1)
        sw,_=raw_sweep(*packet(name),1)
        query=features(record(sw))
        yield name,truth[k,3],pixels,d,query

def zscore(z):
    x=z-z.mean(2,keepdims=True)
    s=np.sqrt((x*x).mean(2,keepdims=True))
    return np.clip(x/(s+.4*s.mean(1,keepdims=True)+.0001),-2.5,2.5)
def shrink(x,kind):
    if kind=='full':return x
    if kind=='rows':return .5*(x[:,::2]+x[:,1::2])
    if kind=='lobe':return .5*(x[:,:,::2]+x[:,:,1::2])
    if kind=='skip':return x[:,:,::2]
    raise ValueError(kind)
def compare(tag,z,x,d,yaw,zone,kind):
    y=zscore(x[None])
    v=REGIONS[zone][None,:,None]**2
    r=shrink(z,kind)
    q=shrink(y*v,kind)
    r=np.rint(r*2.8)/2.8
    r=r/np.sqrt((r*r).sum((1,2),keepdims=True)+50.)
    f=fft.rfft(r,axis=2,workers=2)
    g=fft.rfft(q,axis=2).conj()
    raw=fft.irfft(np.einsum('ijk,jk->ik',f,g[0],optimize=False),axis=1,workers=2)
    x=raw.max(1);angle=np.abs((raw.argmax(1)*math.tau/raw.shape[1]-yaw+math.pi)%math.tau-math.pi)
    good=(d<4.)&(angle<.12)
    return int(np.count_nonzero(x>x[good].max()))if good.any()else len(d)
def test():
    for name,yaw,pix,d,obs in collect():
        y=decode(pix)
        keep=('contrast','relief','long')
        z={k:[]for k in keep}
        for i in range(0,len(y),192):
            r=ref_features(y[i:i+192])
            for k in keep:z[k].append(r[k])
        result=[]
        for m,c in [('contrast',0),('contrast',1),('contrast',2),('relief',0),('long',2)]:
            x=zscore(np.concatenate(z[m]))
            result.append([compare(m,x,obs[m],d,yaw,c,t)for t in ('full','rows','lobe')])
        print(name,len(d),*result,flush=True)
if __name__=='__main__':test()
