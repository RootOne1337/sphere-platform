"""Reusable 96-bearing bank. Apply fixed band filters once at load, then search without re-decoding.
Two packed representations use less memory than a single uncompressed 192-bearing map.
"""
from Field.sa_dense import *

FN=WIDTH//2
BINS=FN*8
SOURCE_CL=SOURCE/'sa_fold.cl'
class Fold:
    def __init__(self,limit=None,*,context=None,existing=0,modes=('contrast','relief'),overlay=None,skyline=False):
        start=time.perf_counter()
        eyes,key=origin()
        meta=read(STAMP)
        if key!=meta['origin']or not meta['complete']or STORE.stat().st_size!=len(eyes)*STEP:raise ValueError('Unverified metre source')
        if not modes or len(set(modes))!=len(modes)or any(m not in MODES for m in modes):raise ValueError('Filter configuration')
        self.count=len(eyes)if limit is None else int(limit)
        if not 0<self.count<=len(eyes):raise ValueError('Invalid tile count')
        self.lock=RLock();self.eyes=eyes[:self.count]
        dev=device()if context is None else context.devices[0]
        self.bytes=self.count*((BINS+4)*len(modes)+5)+FN*HEIGHT*2
        if dev.max_work_group_size<192 or dev.local_mem_size<15000 or 'cl_khr_fp16'not in dev.extensions:raise RuntimeError('Unsuitable device')
        if self.count*BINS>dev.max_mem_alloc_size or self.bytes+existing+48*2**20>dev.global_mem_size*.814:raise MemoryError('GPU buffer budget')
        self.ctx=cl.Context([dev])if context is None else context
        self.queue=cl.CommandQueue(self.ctx)
        self.sky=None
        if skyline:
            from Field.sa_skyline import Skyline
            self.sky=Skyline(self.count,context=self.ctx,existing=existing+self.bytes)
            self.bytes+=self.sky.bytes
        self.prog=cl.Program(self.ctx,kernels()+'\n'+SOURCE_CL.read_text(encoding='utf8')).build(cache_dir=str(CACHE))
        decode=cl.Kernel(self.prog,'decode_tile');fold=cl.Kernel(self.prog,'fold')
        self.turn=cl.Kernel(self.prog,'rotate_folded')
        def alloc(n):return cl.Buffer(self.ctx,cl.mem_flags.READ_WRITE,n)
        self.channels={m:(alloc(BINS*self.count),alloc(4*self.count))for m in modes}
        self.ring=alloc(FN*HEIGHT*2);self.values=alloc(self.count*4);self.shifts=alloc(self.count)
        self.scores=np.empty(self.count,'f');self.yaw=np.empty(self.count,'u1')
        data=alloc(BLOCK*STEP);ref=alloc(BLOCK*WIDTH*HEIGHT);norm=alloc(BLOCK*4)
        total=0
        with STORE.open('rb') as f:
            for item in meta['blocks']:
                b=f.read(item['count']*STEP)
                check_block(b,item)
                n=min(item['count'],self.count-total)
                if n>BLOCK or total+n>self.count:raise ValueError('Unexpected block size')
                pixels=b[:n*STEP]
                if overlay is not None:pixels=overlay.apply(pixels,total,n)
                cl.enqueue_copy(self.queue,data,pixels)
                if self.sky is not None:self.sky.add(self.queue,data,n,total)
                for name,(atlas,size)in self.channels.items():
                    decode(self.queue,(n*WIDTH,),(WIDTH,),data,ref,norm,np.int32(0),np.int32(MODES.index(name)))
                    fold(self.queue,(n*FN,),(FN,),ref,atlas,size,np.int32(total))
                total+=n
                if total==self.count:break
        self.queue.finish()
        if total!=self.count:raise ValueError('Incomplete map read')
        self.rebound=0 if overlay is None else int(overlay.patched)
        if overlay is not None and self.rebound!=int(np.searchsorted(overlay.ids,total)):raise ValueError('Partial correction')
        self.seconds=scale(time.perf_counter()-start)
        print('folded ready',self.count,self.bytes,self.seconds,flush=True)
    @staticmethod
    def template(signature,zone):
        q=template(signature,REGIONS[zone]).astype('f')
        return np.ascontiguousarray((q[::2]+q[1::2])*.70710678,'f2')
    def evaluate(self,signature,mode='contrast',zone=0):
        q=self.template(signature,zone)
        return self.correlate(q,mode)
    def correlate(self,q,mode):
        if q.dtype!=np.float16 or not q.flags.c_contiguous:raise ValueError('Packed template expected')
        if not np.isfinite(q).all()or q.shape!=(FN,HEIGHT):raise ValueError('Invalid measurement')
        with self.lock:
            data,norm=self.channels[mode]
            cl.enqueue_copy(self.queue,self.ring,q)
            for i in range(0,self.count,65536):
                n=min(self.count-i,65536)
                self.turn(self.queue,(n*FN,),(FN,),data,self.ring,norm,self.values,self.shifts,np.int32(i))
            cl.enqueue_copy(self.queue,self.scores,self.values)
            cl.enqueue_copy(self.queue,self.yaw,self.shifts)
            if not np.isfinite(self.scores).all():raise ValueError('Invalid scores')
            return self.scores.copy(),self.yaw.copy()

def verify():
    from Field.sa_dense_test import ref_features
    from Field.sa_fold_eval import shrink,zscore
    bank=Fold(12400)
    raw=np.fromfile(STORE,'u1',12400*STEP).reshape(-1,STEP)
    ids=[2,18,41,144,6021,6144,6319,7375,12004,12316]
    features=ref_features(decode(raw[ids]))
    for mode in bank.channels:
        source=features[mode]
        quant=np.rint(zscore(source)*50.)
        ref=np.rint(shrink(quant,'lobe')*.056).astype('i2').transpose(0,2,1)
        packed=np.empty((bank.count,FN,8),'u1')
        cl.enqueue_copy(bank.queue,packed,bank.channels[mode][0])
        actual=np.stack((packed[ids]&15,packed[ids]>>4),3).reshape(len(ids),FN,16).astype('i2')-7
        error=abs(actual-ref)
        if error.mean()>.01 or error.max()>1:raise ValueError('Packed projection changed')
        for i,k in enumerate(ids):
            roll=(i*23+17)%FN
            x=np.roll(source[i],-2*roll,axis=1)
            raw,d=bank.evaluate(x,mode,1)
            q=bank.template(x,1).astype('f')
            scores=np.array([(np.roll(actual[i],-j,axis=0)*q).sum()for j in range(FN)])
            scores/=np.sqrt((actual[i]**2).sum()+392.)
            if abs(raw[k]-scores.max())>.0015 or (d[k]!=2*scores.argmax()and scores[d[k]//2]<scores.max()-.0002):
                raise ValueError((mode,i,k,roll,d[k],raw[k],scores.max(),scores.argmax()))
        print('ok',mode,int(error.max()),scale(error.mean()),flush=True)
if __name__=='__main__':verify()
