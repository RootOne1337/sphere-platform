"""Paired hard cases, spatial resolution and a compact correlation kernel for a dense map."""
from Field.sa_signature import *

def whiten(y):
    return y-y.mean(2,keepdims=True)
def score(a,b,mask,truth,base):
    n=b.shape[-1]
    bank=fft.rfft(indexed(a,3,mask));query=fft.rfft(indexed(b,0,mask)).conj()
    for i,obs in enumerate(query):
        v=fft.irfft(np.einsum('ijk,jk->ik',bank,obs,optimize=False),axis=1,workers=2)
        true_col=int(np.rint(truth[i,3]*n/math.tau))%n
        delta=np.abs((np.arange(n)-true_col+n//2)%n-n//2)
        ids=base[i][delta[v[base[i]].argmax(1)]<=.021*n]
        best=v[ids].max()if len(ids)else -1.
        rank=int((v.max(1)>best).sum())if best>=0 else len(v)
        yield [rank,scale(best),scale(np.max(v[base[i]][:,delta<.021*n]))]

def measure(width=192,mode=0,n=5500):
    keys,t,xyz,pixels,data,base=trial(n)
    ix=[keys.index(k)for k in HARD]
    t=t[ix];data=data[ix];watch=np.linalg.norm(t[:,None,:3]-xyz[None,:,:],axis=2)
    groups=[np.flatnonzero((row<4.)&(np.arange(len(xyz))>=base))for row in watch]
    masks=[np.array(q,'f')for q in (
        [1.]*16,[1.]*8+[.7,.6,.4,.35]+[.15]*4,[.25,.25,.5,.75,1,1,1,1,1,1,1,1,1,.8,.67,.5],
        [.1]*4+[.5,.65,.9,1,1,1,1,1,1,1,1,1],[.2]*6+[.6,.7,.9,1.,1.,1.1,1.3,1.3,1.2,1.2])]
    keep=['contrast','vertical','detail','long','edge','relief']
    preload={k:[]for k in keep}
    for i in range(0,len(pixels),160):
        for k,r in signals(pixels[i:i+160,:,:,0],pixels[i:i+160,:,:,1],width,16,mode):
            if k in preload:preload[k].append(r.astype('f2'))
    q={k:r for k,r in signals(data,None,width,16)}
    output=[]
    for k in keep:
        ref=np.concatenate(preload.pop(k)).astype('f')
        for m,mask in enumerate(masks):
            result=list(score(ref,q[k],mask,t,groups))
            print(k,m,*(r[0]for r in result),flush=True)
            output.append([k,m,result])
    write(CACHE/f'angular-mask-{width}-{mode}.json',dict(sample=digest(dense_path(n)),reported=output,keys=HARD))
if __name__=='__main__':measure(*map(int,sys.argv[1:]))
