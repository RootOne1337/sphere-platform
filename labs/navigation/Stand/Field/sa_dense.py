"""One packed metre atlas, a bounded OpenCL working tile and contrast-based circular alignment."""
from Field.sa_metre import *
from Field.sa_contrast import signals,indexed,gaussian_filter1d
from Field.rings import polar,cl
from Field.sa_seeds import selected
from threading import RLock

KERNELS=SOURCE/'sa_dense.cl'
MODES=('contrast','relief','vertical','long','detail')
LOOK=np.r_[np.linspace(.232,-.24,21,dtype='f'),np.linspace(-.27,-.88,11)].astype('f')
REGIONS=np.array([
    [1.]*16,
    [.25,.25,.5,.75,1,1,1,1,1,1,1,1,1,.8,.67,.5],
    [.1]*4+[.5,.65,.9]+[1.]*9,
    [1.]*8+[.7,.6,.4,.35]+[.15]*4
],'f')
def kernels():
    def filt(s):
        k=gaussian_filter1d(np.eye(49)[24],s,mode='constant',truncate=2.5)[24:]
        return k[k>0]
    def pair(s):return np.r_[filt(s),filt(.7*s)]
    lines=[]
    for i,arr in enumerate((pair(.64),filt(3.8),pair(.8),pair(2.3),pair(2.4),filt(3.2))):
        values=','.join(f'{v:.13e}f'for v in arr)
        lines.append(f'__constant float W{i}[{len(arr)}]={{'+values+'};')
    return '\n'.join(lines)+'\n'+KERNELS.read_text(encoding='utf8')
def program(ctx):
    return cl.Program(ctx,kernels()).build(cache_dir=str(CACHE))
def device():
    return max((d for p in cl.get_platforms() for d in p.get_devices(cl.device_type.GPU)),
            key=lambda d:(not d.host_unified_memory,d.max_compute_units*d.max_clock_frequency))

def record(light):
    raw,ok=polar(*light.original,light.pitch,384,LOOK,light.focal640)
    if ok.mean()<.975:raise ValueError('Insufficient azimuth data')
    return raw@np.array([.30,.55,.15],'f')

def features(pixels):
    return {k:v[0]for k,v in signals(pixels[None],None,WIDTH,HEIGHT)if k in MODES}
def template(signal,mask):
    # Normalize the reference by global energy in the kernel. Extra elevation weights
    # are on the query so additional passes do not need additional stored references.
    data=indexed(signal[None],0,np.ones(16,'f'))[0]*mask[:,None]**2
    return np.ascontiguousarray(data.T,'f2')

class Metre:
    def __init__(self,limit=None,*,context=None,existing=0):
        self.lock=RLock()
        start=time.perf_counter()
        eyes,key=origin()
        meta=read(STAMP)
        if key!=meta['origin']:raise ValueError('Unverified metre source')
        if limit is None:
            if not meta['complete']or STORE.stat().st_size!=len(eyes)*STEP:raise ValueError('Unfinished map')
            limit=len(eyes)
        self.count=int(limit);self.eyes=eyes[:self.count]
        if self.count<1 or self.count>min(len(eyes),sum(t['count']for t in meta['blocks'])):raise ValueError('Invalid tile count')
        self.tile=min(12288,self.count)
        dev=device()if context is None else context.devices[0]
        self.bytes=self.count*(STEP+9)+self.tile*WIDTH*HEIGHT+WIDTH*HEIGHT*2
        if dev.max_work_group_size<192 or dev.local_mem_size<15000 or 'cl_khr_fp16'not in dev.extensions:raise RuntimeError('Unsuitable device')
        if self.count*STEP>dev.max_mem_alloc_size or self.bytes+existing>dev.global_mem_size*.814:raise MemoryError('GPU buffer budget')
        self.ctx=cl.Context([dev])if context is None else context
        self.queue=cl.CommandQueue(self.ctx)
        self.prog=program(self.ctx)
        self.decode=cl.Kernel(self.prog,'decode_tile');self.turn=cl.Kernel(self.prog,'turn')
        def allocate(n):return cl.Buffer(self.ctx,cl.mem_flags.READ_WRITE,n)
        self.data=cl.Buffer(self.ctx,cl.mem_flags.READ_ONLY,self.count*STEP)
        self.ref=allocate(self.tile*WIDTH*HEIGHT)
        self.ring=allocate(WIDTH*HEIGHT*2)
        self.values=allocate(self.count*4);self.shifts=allocate(self.count);self.norm=allocate(self.count*4)
        self.scores=np.empty(self.count,'f');self.yaw=np.empty(self.count,'u1');self.energy=np.empty(self.count,'f')
        total=0
        with STORE.open('rb') as f:
            for r in meta['blocks']:
                b=f.read(r['count']*STEP)
                check_block(b,r)
                n=min(r['count'],self.count-total)
                cl.enqueue_copy(self.queue,self.data,b[:n*STEP],dst_offset=total*STEP)
                total+=n
                if total==self.count:break
        if total!=self.count:raise ValueError('Short map read')
        self.seconds=scale(time.perf_counter()-start)
        print('metre ready',self.count,self.bytes,self.seconds,flush=True)
    def decode_tile(self,i,n,mode):
        if i<0 or i+n>self.count or n>self.tile or n<=0:raise ValueError('Invalid working tile')
        self.decode(self.queue,(n*WIDTH,),(WIDTH,),self.data,self.ref,self.norm,np.int32(i),np.int32(mode))
    def evaluate(self,signature,mode='contrast',zone=0):
        ref=template(signature,REGIONS[zone])
        with self.lock:
            cl.enqueue_copy(self.queue,self.ring,ref)
            for i in range(0,self.count,self.tile):
                n=min(self.tile,self.count-i)
                self.decode_tile(i,n,MODES.index(mode))
                self.turn(self.queue,(n*WIDTH,),(WIDTH,),self.ref,self.ring,self.values,self.shifts,np.int32(i))
            cl.enqueue_copy(self.queue,self.scores,self.values)
            cl.enqueue_copy(self.queue,self.yaw,self.shifts)
            cl.enqueue_copy(self.queue,self.energy,self.norm)
            if not np.isfinite(self.scores).all():raise ValueError('Invalid rotation result')
            return self.scores*self.energy,self.yaw.copy()
    def find(self,sw,channels=(('contrast',1),),cap=340):
        tic=time.perf_counter()
        signals=features(record(sw))
        data={}
        for name,zone in channels:
            raw,shift=self.evaluate(signals[name],name,zone)
            data[name+str(zone)]=selected(self.eyes,raw,shift,min(self.count,cap))
        return data,scale(time.perf_counter()-tic)
if __name__=='__main__':
    d=device();p=program(cl.Context([d]))
    print('compiled',d.name,p.get_info(cl.program_info.KERNEL_NAMES))
