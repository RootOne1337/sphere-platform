"""Independent CPU reconstruction of the quantised index and all 192 shifts.
Check both normalization and winners, including the end of partial device blocks.
"""
from Field.horizon import *

def decode_cpu(rows,sky=218):
    x=np.stack((rows&15,rows>>4),axis=-1).reshape(len(rows),LOBES,16)
    y=np.where(x==15,sky,14*x).astype('f8')
    y=y*.68+.16*(np.roll(y,1,1)+np.roll(y,-1,1))
    y-=y.mean(1,keepdims=True)
    norm=y/np.sqrt((y*y).mean(1,keepdims=True)+169)
    return np.rint(50*np.clip(norm,-2.5,2.5)).astype('i1')

def verify(bank,queries=3,checks=509):
    rng=np.random.default_rng(358117)
    m=bank.count
    indices=np.unique(np.r_[0,1,16383,16384,65535,65536,m-1,m-2,rng.integers(0,m,checks)])
    indices=indices[(indices>=0)&(indices<m)]
    codes=np.memmap(PACK,mode='r',dtype='u1',shape=(m,LOBES,8))
    ref=decode_cpu(codes[indices],bank.sky)
    norm=1/np.sqrt(.075+np.mean((ref.astype('f')*.02)**2,axis=(1,2)))
    from scipy.fft import rfft,irfft
    source=rfft(ref.astype('f'),axis=1)
    times=[];miss=0;worst=0.;peak=0.;factor=float(abs(bank.factor[indices]-norm).max())
    for i in range(queries):
        q=np.ascontiguousarray(rng.normal(size=(192,16))/145000,dtype='f')
        start=time.perf_counter();gpu=bank.evaluate(q)[indices]
        times.append(time.perf_counter()-start)
        raw=irfft((source*rfft(q,axis=0).conj()).sum(-1),axis=1)
        sel=raw[np.arange(len(indices)),bank.heading[indices]]
        delta=np.abs(gpu-sel)
        gap=raw.max(axis=1)-sel
        miss+=int((gap>.00008).sum())
        peak=max(peak,float(delta.max()));worst=max(worst,float(gap.max()))
    report=dict(count=m,rows=len(indices),queries=queries,headings=192,comparisons=len(indices)*LOBES*queries,
                badWinners=miss,peakValueError=peak,worstGap=worst,factorError=factor,duration=stats(times),device=bank.device)
    print(report,flush=True)
    if miss or peak>.00015 or factor>.00016:raise ValueError('CPU and OpenCL disagree')
    if not bank.preview and bank.sky==218 and queries>=3:save('horizon-check',report)
    return report

if __name__=='__main__':
    verify(Horizon(int(sys.argv[1])if len(sys.argv)>1 else None))
