"""Candidate signal screening, never exposure to positions in production code.
Render a fixed sample per map and evaluate many panorama descriptors against the same negatives.
Only scalar responses and temporary diagnostic range/brightness samples are used here.
"""
from Field.sa_axiscast import *
from Field.survey_grid import GRID
from scipy.spatial import cKDTree
from scipy import fft
from scipy.ndimage import gaussian_filter1d
from contextlib import closing

ALT=np.linspace(.232,-.24,21,dtype='f')
ALT=np.r_[ALT,np.linspace(-.27,-.88,11)].astype('f')
N=384
# Negative index samples are uniform over the frozen coarse map.
def dev():
    return [f'district-{k:02d}'for k in range(24)if k!=9]+[f'hold-{k:02d}'for k in range(24)if k!=8]+[f'offset-{k:02d}'for k in range(14)]
def poses(keys):
    pos=[]
    for k in keys:
        truth=read(NATIVE/f'{k}-truth.json')
        if truth['source']!=digest(NATIVE/f'{k}-ring.npz'):raise ValueError('Different photo')
        p=next(x for x in truth['skeleton']if x[0]>=0)
        pos.append([*p[13:16],math.atan2(p[17],p[16])])
    return np.array(pos)
def subset(n):
    keys=dev()
    target=poses(keys)
    eyes=np.load(GRID)['eyes'].astype('f')
    tree=cKDTree(eyes)
    neighbours=tree.query(target[:,:3],k=16)[1]
    ids=np.unique(np.r_[np.random.default_rng(90028).choice(len(eyes),n,False),neighbours.ravel()])
    xyz=eyes[ids]
    return keys,target,ids,xyz
def sample(world,xyz,n=N,latitude=ALT):
    rays=directions(np.arange(n)*math.tau/n,latitude).reshape(-1,3)
    h=len(latitude);size=len(xyz)
    flat=np.broadcast_to(rays,(size,len(rays),3))
    origins=np.broadcast_to(xyz[:,None,:],flat.shape)
    rgb,z=world.sample(origins.reshape(-1,3),flat.reshape(-1,3))
    y=np.rint(rgb@np.array([.30,.55,.15],'f'))
    return np.stack((y,np.where(z>0,np.clip(z*2,1,255),0)),1).reshape(size,h,n,2).astype('u1')
def diagnostic_path(n):
    if not 128<=n<=12288:raise ValueError('Too many samples')
    return CACHE/f'angular-check-{n}.npz'
def build(n):
    keys,target,idx,xyz=subset(n)
    path=diagnostic_path(n)
    if path.exists():raise FileExistsError(path)
    if shutil.disk_usage(HOME).free<15*2**30:raise RuntimeError('Free space guard')
    allxyz=np.vstack((xyz,target[:,:3])).astype('f')
    with closing(WorldRays())as world:
        t=time.perf_counter()
        block=[]
        for i in range(0,len(allxyz),48):
            block.append(sample(world,allxyz[i:i+48]))
            if i%960==0:print('sample',i,len(allxyz),scale(time.perf_counter()-t),flush=True)
        reference=np.concatenate(block)
        print('sampled',len(reference),reference.nbytes,scale(time.perf_counter()-t),flush=True)
    pixels=[]
    for name in keys:
        sw,_=raw_sweep(*packet(name),1)
        raw,valid=polar(*sw.original,sw.pitch,N,ALT,sw.focal640)
        if valid.mean()<.985:raise ValueError('Insufficient camera data '+name)
        pixels.append(raw@np.array([.30,.55,.15],'f'))
    np.savez(path,revision=REV,keys=np.array(keys),target=target,index=idx,xyz=xyz,reference=reference,query=np.array(pixels,'f'),lat=ALT,n=N)

def preprocess(image,depth=None):
    m=image.astype('f')
    if depth is not None:m=np.where(depth>0,m,82.).astype('f')
    y=np.log(m+12.)
    def avg(a,n,axis=2):return gaussian_filter1d(a,n,axis,mode='wrap'if axis==2 else 'nearest',truncate=2.5)
    def g(a,t):return avg(avg(a,t),t*.70,1)
    def pool(a):return avg(a,1.)[:,::2,::2]
    def high(a,t):return a-avg(a,t)
    def contrast(x,noise=.025):
        return x/np.sqrt(g(x*x,3.8)+noise**2)
    def derivatives(a):
        return np.roll(a,-1,2)-np.roll(a,1,2),np.gradient(a,axis=1)*1.3
    x=g(y,.76)
    u,v=derivatives(x)
    w2=u*u+v*v
    z=np.sqrt(w2+.055**2)
    norm=contrast(high(x,5.1))
    yield 'lum',pool(x)
    yield 'contrast',pool(norm)
    yield 'detail',pool(high(x,5.))
    yield 'horizontal',pool(u/z)
    yield 'vertical',pool(v/z)
    yield 'grad',pool(z**.55)
    yield 'energy',pool(np.sqrt(abs(y-g(y,1.3))))
    yield 'polarity',pool((u*u-v*v)/z**2)
    yield 'folded',pool(2*u*v/z**2)
    yield 'xline',pool(abs(u/z))
    yield 'yline',pool(abs(v/z))
    yield 'edge',pool(contrast(y-g(y,1.7)))
    yield 'corners',pool(np.minimum(abs(u/z),abs(v/z)))
    yield 'grain',pool(abs(y-g(y,.75))**.35)
    yield 'coarse',pool(contrast(high(x,15.)))
    yield 'logboost',pool(high(x,12.)+z*.52)
    yield 'xlap',pool(high(contrast(high(x,6.)),2.55))
    yield 'rank',pool(np.sign(high(x,2.1)))
    yield 'orientation',pool((u*u-v*v)/(g(w2,1.75)+.006))
    yield 'dark',pool(x-.65*avg(x,6.5))
    yield 'horizon',pool(g(y,2.3))
    yield 'strong',pool(np.tanh(z/.22))
    yield 'long',pool(contrast(g(y,1.6)-g(y,4.)))
    yield 'xpositive',pool(np.maximum(u,0.)/z)
    yield 'ypositive',pool(np.maximum(v,0.)/z)

def encode(x):
    y=x-x.mean(-1,keepdims=True)
    std=np.sqrt((y*y).mean(-1,keepdims=True))
    p=(y/(std+std.mean(1,keepdims=True)*.4+.0001)).clip(-2.5,2.5)
    weight=np.array([.65,.85,.95,1,1,1,1,1,1,1,1,1.,1,.9,.8,.67],'f')
    f=p*weight[None,:,None]
    return fft.rfft(f/np.sqrt((f*f).sum((1,2),keepdims=True)+100.),axis=-1)
def evaluate(n,selected,channels=None):
    path=diagnostic_path(n)
    with np.load(path,allow_pickle=False)as data:
        if str(data['revision'])!=REV or not np.array_equal(data['lat'],ALT):raise ValueError('Different map')
        keys=data['keys'].tolist();target=data['target'];xyz=data['xyz'];a=data['reference'];q=data['query']
    if not selected:selected=keys
    j=[keys.index(k)for k in selected];target=target[j];q=q[j]
    watch=np.linalg.norm(target[:,None,:3]-xyz[None,:,:],axis=2)
    if channels is None:channels=[k for k,_ in preprocess(q[:1])]
    num=len(xyz)
    print('measure',num,len(j),flush=True)
    result=[]
    # Float matrices are deliberately bounded by n, not the size of the full map.
    cached={k:[] for k in channels}
    for i in range(0,len(a),96):
        for k,r in preprocess(a[i:i+96,:,:,0],a[i:i+96,:,:,1]):
            if k in cached:cached[k].append(r.astype('f2'))
    for channel,b in preprocess(q):
        if channel not in cached:continue
        qr=encode(b).conj()
        ref=encode(np.concatenate(cached.pop(channel)).astype('f'))
        metric=[]
        for i,obs in enumerate(qr):
            def response(r):
                return fft.irfft(np.einsum('ijk,jk->ik',r,obs,optimize=False),axis=1,workers=2)
            v=response(ref[:num])
            true_col=int(np.rint(target[i,3]*(N//2)/math.tau))%(N//2)
            delta=np.abs((np.arange(N//2)-true_col+N//4)%(N//2)-N//4)
            subset=np.flatnonzero(watch[i]<10.)
            error=delta[v[subset].argmax(1)]
            ids=subset[error<=4]
            best=v[ids].max()if len(ids)else -1.
            rank=int((v.max(1)>best).sum())if best>=0 else num
            exact=response(ref[num+j[i]:num+j[i]+1])[0]
            direct=float(exact[delta<=1].max())
            energy=scale((v.max(1)>direct).mean())
            metric.append([rank,scale(best),scale(direct),energy])
        result.append((channel,metric))
        print(channel,*(m[0]for m in metric),'exact',sum(m[3]<.001 for m in metric),flush=True)
    write(CACHE/f'angular-measures-{n}.json',dict(sample=digest(path),keys=selected,reported=result))
if __name__=='__main__':
    if sys.argv[1]=='draw':build(int(sys.argv[2]))
    else:evaluate(int(sys.argv[2]),sys.argv[3:])
