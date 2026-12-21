"""Unsigned angular contrast around the horizon, with a CPU reference and bounded GPU search."""
from Field.sa_dense import *
from Field.sa_split_index import Overlay
from scipy.ndimage import gaussian_filter1d

COLS=WIDTH//2
BANDS=8
INPUT=SOURCE/'sa_skyline.cl'

def strength(x):
    blur=gaussian_filter1d(x,.55,axis=2,mode='wrap',truncate=2.3)
    dx=np.roll(blur,1,2)-np.roll(blur,-1,2)
    return np.sqrt(dx*dx+.00004)

def normalize(x):
    delta=x-x.mean(2,keepdims=True)
    t=delta/np.sqrt((delta*delta).mean(2,keepdims=True)+.04*(x*x).mean((1,2),keepdims=True)+.001)
    return ((t[:,:,::2]+t[:,:,1::2])*.5).clip(-2.8,2.8)

def reference(data):
    a=decode(data,sky=335.)[:,:BANDS]
    c=np.rint(normalize(strength(a))*2.5)
    norms=1./np.sqrt((c*c).sum((1,2))+93.75)
    return c,norms

def query(rgb,*,phase=0,colour=.60):
    # All operations are within each elevation band. A lighting gradient in the
    # vertical direction should not create a strong response along the skyline.
    a=rgb@np.asarray([.30,.55,.15],'f')
    def angular(x):
        return gaussian_filter1d(x,.91,axis=2,mode='wrap',truncate=2.3)[:,:2*BANDS:2,phase::2]
    lum=angular(np.log(a+12.))
    chroma=angular((rgb[:,:,:,2]-rgb[:,:,:,0])/(a+24.))
    w=normalize(strength(lum)+colour*strength(chroma))
    return w/np.sqrt((w*w).sum((1,2),keepdims=True)+15.)

def measured(sw):
    rgb,ok=polar(*sw.original,sw.pitch,384,LOOK[:2*BANDS],sw.focal640)
    if ok.mean()<.975:raise ValueError('Insufficient azimuth data')
    return rgb[None].astype('f')

class Skyline:
    def __init__(self,count,*,context=None,existing=0):
        self.count=count
        if not 0<count<4_400_000:raise ValueError('Invalid station count')
        dev=device()if context is None else context.devices[0]
        self.bytes=count*(COLS*4+9)+COLS*BANDS*2
        if dev.max_work_group_size<WIDTH or dev.local_mem_size<8192 or 'cl_khr_fp16'not in dev.extensions:raise RuntimeError('Unsuitable device')
        if count*COLS*4>dev.max_mem_alloc_size or self.bytes+existing+48*2**20>dev.global_mem_size*.814:raise MemoryError('GPU buffer budget')
        self.ctx=cl.Context([dev])if context is None else context
        self.queue=cl.CommandQueue(self.ctx)
        self.prog=cl.Program(self.ctx,INPUT.read_text(encoding='utf8')).build(cache_dir=str(CACHE))
        self.init=cl.Kernel(self.prog,'encode_sky');self.turn=cl.Kernel(self.prog,'vote_sky')
        self.lock=RLock()
        def alloc(n):return cl.Buffer(self.ctx,cl.mem_flags.READ_WRITE,n)
        self.bank=alloc(count*COLS*4);self.energy=alloc(count*4)
        self.ring=alloc(COLS*BANDS*2);self.values=alloc(count*4);self.shifts=alloc(count)
        self.scores=np.empty(count,'f');self.yaw=np.empty(count,'u1')
        self.ready=0
    def add(self,queue,tile,n,first):
        if first!=self.ready or n<=0 or n>BLOCK or first+n>self.count:raise ValueError('Discontinuous map')
        self.init(queue,(n*WIDTH,),(WIDTH,),tile,self.bank,self.energy,np.int32(first))
        self.ready+=n
    def evaluate(self,q):
        if self.ready!=self.count:raise ValueError('Partial map')
        if q.shape!=(BANDS,COLS)or not np.isfinite(q).all():raise ValueError('Invalid signature')
        with self.lock:
            cl.enqueue_copy(self.queue,self.ring,np.ascontiguousarray(q.T,'f2'))
            for first in range(0,self.count,65536):
                n=min(self.count-first,65536)
                self.turn(self.queue,(n*COLS,),(COLS,),self.bank,self.ring,self.energy,self.values,self.shifts,np.int32(first))
            cl.enqueue_copy(self.queue,self.scores,self.values)
            cl.enqueue_copy(self.queue,self.yaw,self.shifts)
            if not np.isfinite(self.scores).all():raise RuntimeError('Non-finite votes')
            return self.scores.copy(),self.yaw.copy()
    def load(self,overlay=None):
        data=cl.Buffer(self.ctx,cl.mem_flags.READ_ONLY,BLOCK*STEP)
        meta=read(STAMP)
        eyes,key=origin()
        if not meta['complete']or meta['origin']!=key or len(eyes)!=self.count:raise ValueError('Invalid metre index')
        with STORE.open('rb') as f:
            for item in meta['blocks']:
                b=f.read(item['count']*STEP)
                check_block(b,item)
                if overlay is not None:b=overlay.apply(b,self.ready,item['count'])
                cl.enqueue_copy(self.queue,data,b)
                self.add(self.queue,data,item['count'],self.ready)
        self.queue.finish()
        return eyes
