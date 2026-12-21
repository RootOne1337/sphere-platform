"""Share the read-only, four-bit sky index between different lighting and gradient projections.
The working buffer holds a single tile. Each queue is sequential, with identical arithmetic to Horizon.
"""
from Field.horizon import *

class Packed:
    def __init__(self,diagnostic_limit=None):
        data,stamp=design()
        meta=read(META)
        n=len(data['eyes'])
        if stamp!=meta['stamp']or not meta['complete']or meta['bytes']!=n*STRIDE or PACK.stat().st_size!=meta['bytes']:
            raise ValueError('Polar map identity changed')
        self.preview=diagnostic_limit is not None
        self.count=min(int(diagnostic_limit),n)if self.preview else n
        self.eyes=data['eyes'][:self.count]
        dev=max((d for p in cl.get_platforms() for d in p.get_devices(cl.device_type.GPU)),
            key=lambda d:(not d.host_unified_memory,d.max_compute_units*d.max_clock_frequency))
        self.tile=24576
        self.bytes=(self.count+self.tile*2)*STRIDE
        if self.bytes>min(dev.global_mem_size*.38,dev.max_mem_alloc_size)or dev.max_work_group_size<192:raise RuntimeError('Incompatible device')
        if not dev.double_fp_config or dev.local_mem_size<24576:raise RuntimeError('FP64 required to decode cache')
        self.device=dev.name
        self.ctx=cl.Context([dev]);self.queue=cl.CommandQueue(self.ctx)
        self.data=cl.Buffer(self.ctx,cl.mem_flags.READ_ONLY,self.count*STRIDE)
        self.scratch=cl.Buffer(self.ctx,cl.mem_flags.READ_WRITE,self.tile*STRIDE*2)
        fh=hashlib.sha256()
        with PACK.open('rb') as f:
            for start in range(0,self.count,self.tile):
                size=min(self.tile,self.count-start)*STRIDE
                block=f.read(size)
                if len(block)!=size:raise IOError('Short packed read')
                cl.enqueue_copy(self.queue,self.data,block,dst_offset=start*STRIDE)
                fh.update(block)
        if not self.preview and fh.hexdigest()!=meta['sha256']:raise ValueError('Bad map digest')
        import threading
        self.mutex=threading.Lock()

class Projection:
    select=Horizon.select
    def __init__(self,shared,sky=127,prefix=''):
        self.shared=shared;self.eyes=shared.eyes;self.count=shared.count
        self.ctx=shared.ctx;self.queue=shared.queue;self.preview=shared.preview
        self.sky=sky;self.device=shared.device
        if not isinstance(sky,int)or sky<1 or sky>255:raise ValueError('Invalid sky')
        code=CODE.replace('(double16)218.0',f'(double16){sky}.0')
        # Read the source by absolute row. The temporary map is addressed relative to the tile.
        if code.count('packed[idx*N+j]')!=1 or code.count('bank[i*N+j]')!=2:raise RuntimeError('Map kernel signature changed')
        code=code.replace('packed[idx*N+j]','packed[i*N+j]').replace('bank[i*N+j]','bank[get_group_id(0)*N+j]')
        program=cl.Program(self.ctx,prefix+code).build(cache_dir=str(CACHE))
        self.decode=cl.Kernel(program,'build')
        self.kernel=cl.Kernel(program,'rotate')
        self.bytes=self.count*9+LOBES*16*4
        def buffer(n):return cl.Buffer(self.ctx,cl.mem_flags.READ_WRITE,n)
        self.query=buffer(LOBES*16*4);self.modifier=buffer(self.count*4)
        self.rot=buffer(self.count);self.result=buffer(self.count*4)
        self.factor=None
        self.score=np.empty(self.count,'f');self.heading=np.empty(self.count,'u1')
    def evaluate(self,q):
        if q.shape!=(LOBES,16)or q.dtype!=np.float32 or not q.flags.c_contiguous or not np.isfinite(q).all():
            raise ValueError('Invalid packed query')
        b=self.shared
        with b.mutex:
            cl.enqueue_copy(self.queue,self.query,q)
            for i in range(0,self.count,b.tile):
                shape=(min(b.tile,self.count-i)*LOBES,)
                self.decode(self.queue,shape,(LOBES,),b.data,b.scratch,self.modifier,np.int32(i))
                self.kernel(self.queue,shape,(LOBES,),b.scratch,self.query,self.result,self.rot,np.int32(i))
            cl.enqueue_copy(self.queue,self.score,self.result)
            cl.enqueue_copy(self.queue,self.heading,self.rot)
            if self.factor is None:
                self.factor=np.empty(self.count,'f')
                cl.enqueue_copy(self.queue,self.factor,self.modifier)
                if not np.isfinite(self.factor).all()or self.factor.min()<.38 or self.factor.max()>3.652:raise ValueError('Illegal normalization')
        if self.heading.max()>=LOBES or not np.isfinite(self.score).all()or abs(self.score).max()>126*abs(q).sum()+1.e-6:
            raise ValueError('Invalid score')
        return self.score

def validate(whole=False):
    from Field.sa_gradient import constants
    from Field.sa_exposure import raw_sweep,packet,exposures
    first=raw_sweep(*packet('district-04'),1)[0]
    query=dict(exposures(first))['horizontal']
    stop=None if whole else 51473
    tic=time.perf_counter();b=Packed(stop);duration=scale(time.perf_counter()-tic)
    results=[];total=b.bytes
    for sky,prefix in ((127,''),(72,''),(218,constants()),(218,'')):
        tick=time.perf_counter()
        alternate=Projection(b,sky,prefix)
        total+=alternate.bytes
        init=scale(time.perf_counter()-tick)
        previous=Horizon(stop,sky=sky,prefix=prefix)
        tick=time.perf_counter();old=previous.evaluate(query);a=scale(time.perf_counter()-tick)
        tick=time.perf_counter();new=alternate.evaluate(query);c=scale(time.perf_counter()-tick)
        maximum=np.max(np.abs(old-new));factor=np.max(np.abs(previous.factor-alternate.factor))
        changed=np.count_nonzero(alternate.heading!=previous.heading)
        if changed or maximum>2.e-6 or factor>2.e-6:raise RuntimeError((changed,maximum,factor))
        print(sky,'max',maximum,'factors',factor,'yaw changed',changed,a,c,flush=True)
        results.append(dict(sky=sky,gradient=bool(prefix),maximum=float(maximum),factors=float(factor),
            changedHeading=int(changed),expanded=a,packed=c,setup=init))
        del previous,alternate
    print('shared',b.count,total,flush=True)
    if whole:save('sa-packed',dict(count=b.count,shared=total,expanded=b.count*STRIDE*8,load=duration,compared=results))

if __name__=='__main__':validate('--full'in sys.argv)
