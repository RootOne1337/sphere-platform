"""Calibrate compression on the development cohort and spatially independent distractor samples.
Scores count higher-ranking locations in the sample, never estimate full-map success rates.
"""
from Field.sa_neighbours import *

HARD=[f'hold-{k:02d}'for k in (0,1,2,5,13,16,19,20)]

def signals(image,depth=None,width=192,rows=16,mode=0):
    scale=384//width;step=32//rows
    if 384%width or 32%rows:raise ValueError('Grid dimensions')
    s=image.astype('f')
    if depth is not None:s=np.where(depth>0,s,84.).astype('f')
    y=np.log(s+12.)
    def avg(a,n,axis=2):return gaussian_filter1d(a,n,axis,mode='wrap'if axis==2 else 'nearest',truncate=2.5)
    def g(a,t):return avg(avg(a,t),t*.70,1)
    if depth is None or mode==1:
        y=avg(avg(y,.76*scale/2),.53*step/2,1)[:,::step,::scale]
    else:y=y[:,::step,::scale]
    def high(a,t):return a-avg(a,t)
    def contrast(x,noise=.025):
        return x/np.sqrt(g(x*x,2.4)+noise**2)
    x=g(y,.64)
    u=np.roll(x,-1,2)-np.roll(x,1,2)
    v=np.gradient(x,axis=1)*1.3
    z=np.sqrt(u*u+v*v+.065**2)
    yield 'contrast',contrast(high(x,3.8))
    yield 'detail',high(x,3.2)
    yield 'horizontal',u/z
    yield 'vertical',v/z
    yield 'long',contrast(g(y,.8)-g(y,2.3))
    yield 'ypositive',np.maximum(v,0.)/z
    yield 'polarity',(u*u-v*v)/z**2
    yield 'edge',contrast(y-g(y,1.1))
    yield 'energy',np.sqrt(abs(y-g(y,.9)))
    yield 'yline',abs(v/z)
    yield 'xline',abs(u/z)
    yield 'angled',v/z+u/z*.5
    yield 'angled2',v/z-u/z*.5
    yield 'mix',v/z-.55*contrast(high(x,3.8))+.25*u/z
    yield 'relief',v/z+.55*contrast(high(x,3.8))-.25*u/z

def indexed(x,quant=0,weights=None):
    if weights is None:weights=np.interp(np.arange(x.shape[1])*16/x.shape[1],[0.,2.,8.,12.,16.],[.63,1.,1.,.96,.68]).astype('f')
    y=x-x.mean(-1,keepdims=True)
    s=np.sqrt((y*y).mean(-1,keepdims=True))
    z=(y/(s+s.mean(1,keepdims=True)*.4+.0001)).clip(-2.5,2.5)
    if quant:z=np.rint(z*quant)/quant
    w=z*weights[None,:,None]
    return w/np.sqrt((w*w).sum((1,2),keepdims=True)+100.)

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
