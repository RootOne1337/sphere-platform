"""Calibrate compression on the development cohort and spatially independent distractor samples.
Scores count higher-ranking locations in the sample, never estimate full-map success rates.
"""
from Field.sa_neighbours import *

HARD=[f'hold-{k:02d}'for k in (0,1,2,5,13,16,19,20)]

from Field.sa_contrast import signals,indexed

def assess(n,width=192,rows=16,mode=0,selected=HARD,channels=None):
    keys,target,xyz,data,query,base=trial(n)
    if selected is None:selected=keys
    j=[keys.index(k)for k in selected];target=target[j];query=query[j]
    watch=np.linalg.norm(target[:,None,:3]-xyz[None,:,:],axis=2)
    if channels is None:channels=[k for k,_ in signals(query[:1])]
    cached={k:[] for k in channels}
    for i in range(0,len(data),160):
        for k,r in signals(data[i:i+160,:,:,0],data[i:i+160,:,:,1],width,rows,mode):
            if k in cached:cached[k].append(r.astype('f2'))
    values=[]
    for channel,b in signals(query,None,width,rows):
        if channel not in cached:continue
        qr=fft.rfft(indexed(b)).conj()
        ref=fft.rfft(indexed(np.concatenate(cached.pop(channel)).astype('f'),3))
        metric=[]
        for i,obs in enumerate(qr):
            v=fft.irfft(np.einsum('ijk,jk->ik',ref,obs,optimize=False),axis=1,workers=2)
            true_col=int(np.rint(target[i,3]*width/math.tau))%width
            delta=np.abs((np.arange(width)-true_col+width//2)%width-width//2)
            subset=np.flatnonzero((watch[i]<4.)&(np.arange(len(xyz))>=base))
            error=delta[v[subset].argmax(1)]
            ids=subset[error<=.021*width]
            best=v[ids].max()if len(ids)else -1.
            rank=int((v.max(1)>best).sum())if best>=0 else len(v)
            metric.append([rank,scale(best)])
        values.append([channel,metric])
        print(channel,*(m[0]for m in metric),'first',sum(m[0]==0 for m in metric),flush=True)
    write(CACHE/f'angular-{width}-{rows}-{mode}-{len(j)}.json',dict(sample=digest(dense_path(n)),keys=selected,reported=values))

if __name__=='__main__':
    for spec in sys.argv[1:]:
        w,h,m=map(int,spec.split('-'))
        print(spec,flush=True)
        assess(5500,w,h,m)
