"""Whole-map circular search on GPU. The search has no route, pose or area input."""
from Field import *
import cv2
import pyopencl as cl
from scripts.pilot.world_map_lab.visual_sweep import observed_views
from dataclasses import dataclass

AZ, PHASES = 72, 2
PITCH = np.linspace(.78,-.9,12)[2:10]
F = 201.0
CL = r"""
__kernel void encode(__global const ushort *rgb, __global const ushort *depth,
                     __global char8 *bank, int start) {
    // One group processes two points. Keep quantised, softly normalised bands.
    int i=get_local_id(0), k=i/72, j=i%72, p=get_group_id(0)*2+k;
    __local float8 buf[144];
    float8 x;
    for(int r=0;r<8;r++) {
        int idx=p*864+144+r*72+j;
        int c=rgb[idx], d=depth[idx];
        float y=(c>>11)*2.46f + ((c>>5)&63)*2.22f+(c&31)*1.23f;
        x[r]=!d ? 218.f : mix(y,189.f,fmin(.70f,d*.000030f));
    }
    buf[i]=x;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int s=36;s>=9;s>>=1) {
        if(j<s)buf[i]+=buf[i+s];
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    float8 mean=0.f;
    for(int z=k*72;z<k*72+9;z++)mean+=buf[z];
    x-=mean*(1.f/72.f);
    barrier(CLK_LOCAL_MEM_FENCE);
    buf[i]=x*x;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int s=36;s>=9;s>>=1) {
        if(j<s)buf[i]+=buf[i+s];
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    float8 var=0.f;
    for(int z=k*72;z<k*72+9;z++)var+=buf[z];
    float8 u=clamp(x*rsqrt(256.f+var*(1.f/72.f)),-2.5f,2.5f);
    bank[(p+start)*72+j]=convert_char8_sat_rte(50.f*u);
}
__kernel void search(__global const char8 *bank,__constant const float8 *q,
                     __global float *scores, __global uchar *angle, int start){
    int i=get_local_id(0), k=i/72, j=i%72, p=get_group_id(0)*2+k+start;
    __local char8 tmp[288];
    int a=i+k*72;
    tmp[a+72]=tmp[a]=bank[p*72+j];
    barrier(CLK_LOCAL_MEM_FENCE);
    float v0=0.f, v1=0.f;
    #pragma unroll 4
    for(int n=0;n<72;n++){
        float8 h=convert_float8(tmp[a+n]);
        float8 b=q[n], c=q[n+72];
        v0+=dot(h.lo,b.lo)+dot(h.hi,b.hi);
        v1+=dot(h.lo,c.lo)+dot(h.hi,c.hi);
    }
    barrier(CLK_LOCAL_MEM_FENCE);
    __local float best[144]; __local uchar index[144];
    best[i]=fmax(v0,v1);
    index[i]=j*2+(v1>v0);
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int s=36;s>=9;s>>=1) {
        if(j<s && best[i]<best[i+s]){
            best[i]=best[i+s];index[i]=index[i+s];
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(!j){
        int winner=i;
        for(int z=i+1;z<i+9;z++)if(best[winner]<best[z])winner=z;
        scores[p]=best[winner];angle[p]=index[winner];
    }
}
"""

def read_frames(paths):
    images=[cv2.imread(str(path)) for path in paths]
    if not images or any(img is None for img in images):raise ValueError('bad_input')
    return [cv2.resize(img,(640,360),interpolation=cv2.INTER_AREA) for img in images]

def polar(images,headings,pitch,az=144,elevations=PITCH,focal=F):
    # For query heading h in the map, the matching reference is q(lambda-h).
    lng,lat=np.meshgrid(np.arange(az)*math.tau/az,elevations)
    win=np.zeros_like(lng)
    pixels=np.zeros((*lng.shape,3),np.float32)
    for frame,heading in zip(images,headings):
        h,w=frame.shape[:2];f=focal*w/640
        proj=np.cos(lng-heading)*np.cos(lat)
        depth=proj*np.cos(pitch)+np.sin(lat)*np.sin(pitch)
        inv=f/depth.clip(.05)
        x=w*.5-.5-inv*np.sin(lng-heading)*np.cos(lat)
        y=h*.5-.5-inv*(np.sin(lat)*np.cos(pitch)-proj*np.sin(pitch))
        ok=(x>0)&(x<w-1)&(y>0)&(y<h-1)&(depth>win)
        if ok.any():
            p=cv2.remap(frame,x.astype('f'),y.astype('f'),cv2.INTER_LINEAR)
            pixels[ok]=p[ok,::-1];win[ok]=depth[ok]
    # A narrow-FOV stitched sweep cannot see zenith and ground. Only use measured rays.
    if hasattr(headings,'latitude'):
        lo,hi=headings.latitude
        win[(lat<lo)|(lat>hi)]=0
    return pixels,win>0

def covered_views(images,calibrated=None):
    if calibrated is not None:return images,*calibrated
    _,data,_=observed_views(images,F,reconnect=True)
    if not len(data['sourceIds'])or data['sourceIds'][0]!=0:raise ValueError('missing_reference_view')
    if data['maxGapDeg']>113:raise ValueError('incomplete_sweep')
    return [images[j]for j in data['sourceIds']],np.radians(data['relativeDeg']),data['pitch']

def descriptor(images,calibrated=None):
    frames,heads,pitch=covered_views(images,calibrated)
    coarse=[cv2.GaussianBlur(im,(0,0),4.0)for im in frames]
    rgb,mask=polar(coarse,heads,pitch)
    y=(rgb*np.array([.30,.55,.15])).sum(-1)
    if mask.mean()<.78:raise ValueError('insufficient_coverage')
    mean=lambda val: (mask*val).sum(1,keepdims=True)/mask.sum(1,keepdims=True).clip(1)
    y=(y-mean(y))*mask
    scale_y=np.maximum(5,np.std(y)*.44)
    norm=np.clip(y/np.sqrt(mean(y*y)+scale_y**2),-2.5,2.5)
    importance=np.array([.8,1,1.3,1.6,1.3,1.,.75,.65])
    q=norm.T*importance
    shifted=np.stack([q[::2],np.roll(q[1::2],1,axis=0)])
    return np.ascontiguousarray(shifted/28800,dtype='f').reshape(144,8),pitch

@dataclass(frozen=True)
class Hit:
    index:int
    eye:list
    heading:float
    score:float

class Bank:
    def __init__(self,mode=0,device=None):
        start=time.perf_counter()
        if device is None:
            device=max((d for p in cl.get_platforms() for d in p.get_devices(cl.device_type.GPU)),
                       key=lambda a:(not a.host_unified_memory,a.max_compute_units*a.max_clock_frequency))
        self.device=device.name;self.ctx=cl.Context([device]);self.queue=cl.CommandQueue(self.ctx)
        program=cl.Program(self.ctx,CL).build(cache_dir=str(CACHE))
        encode=program.encode;self.search=program.search
        z=np.load(WORLD/'positions.npz'); self.mode=mode
        self.ids=(np.flatnonzero(z['modes']==mode)if mode else np.arange(len(z['modes']))).astype(np.int32)
        self.xyz=z['xyz'][self.ids];self.eyes=z['eyes'][self.ids]
        self.count=len(self.ids);n=(self.count+3)//4*4
        self.bytes=n*576
        if self.bytes>min(device.global_mem_size*.5,device.max_mem_alloc_size):raise RuntimeError('Insufficient memory')
        flags=cl.mem_flags
        self.gpu=cl.Buffer(self.ctx,flags.READ_WRITE,self.bytes)
        self.scores=cl.Buffer(self.ctx,flags.WRITE_ONLY,n*4); self.yaw=cl.Buffer(self.ctx,flags.WRITE_ONLY,n)
        self.q=cl.Buffer(self.ctx,flags.READ_ONLY,144*8*4)
        self.host=np.empty(n,np.float32);self.heading=np.empty(n,np.uint8)
        self.populate(encode,n,mode)
        self.queue.finish()
        self.init=time.perf_counter()-start
        print(self.device,self.count,'vectors',self.bytes,'bytes','init',round(self.init,3),flush=True)

    def populate(self,encode,n,mode):
        flags=cl.mem_flags
        arrays=[np.load(WORLD/('world-'+name+'.npy'),mmap_mode='r')for name in ('rgb565','depth-cm')]
        chunk=65536
        buffers=[cl.Buffer(self.ctx,flags.READ_ONLY,chunk*1728)for _ in arrays]
        for j in range(0,n,chunk):
            m=min(j+chunk,n)-j
            for b,a in zip(buffers,arrays):
                view=a[self.ids[j:j+m]] if mode else a[j:j+m]
                cl.enqueue_copy(self.queue,b,view)
            encode(self.queue,(m*72,),(144,),*buffers,self.gpu,np.int32(j))
    def evaluate(self,q):
        if q.shape!=(144,8) or q.dtype!=np.float32 or not q.flags.c_contiguous or not np.isfinite(q).all():
            raise ValueError('invalid_descriptor')
        cl.enqueue_copy(self.queue,self.q,q)
        n=self.host.size
        for start in range(0,n,262144):
            m=min(n-start,262144)
            self.search(self.queue,(m*72,),(144,),self.gpu,self.q,self.scores,self.yaw,np.int32(start))
        cl.enqueue_copy(self.queue,self.host,self.scores)
        cl.enqueue_copy(self.queue,self.heading,self.yaw)
        score=self.host[:self.count]
        bound=126*abs(q).reshape(2,-1).sum(axis=1).max()+.00001
        if not np.isfinite(score).all() or np.max(np.abs(score))>bound or self.heading[:self.count].max()>143:
            raise RuntimeError('Invalid GPU result, no position will be returned')
        return score

    def locate(self,images,k=128,radius=6.,calibrated=None):
        tick=time.perf_counter()
        q,pitch=descriptor(images,calibrated)
        gpu=time.perf_counter()
        scores=self.evaluate(q)
        rank=time.perf_counter()
        selected=self.select(scores,k,radius)
        end=time.perf_counter()
        return selected,dict(pitch=pitch,projection=gpu-tick,gpu=rank-gpu,top=end-rank,total=end-tick)

    def select(self,scores,k,radius):
        size=min(k*48,self.count)
        ids=np.argpartition(scores,-size)[-size:]
        ids=ids[np.argsort(-scores[ids])]
        selected=[];grid=set()
        for i in ids:
            x,y,z=self.eyes[i];cell=(int(x//radius),int(y//radius),int(z//(radius*.6)))
            if cell in grid:continue
            selected.append(Hit(int(self.ids[i]),self.eyes[i].tolist(),angle(int(self.heading[i])*math.tau/144),float(scores[i])))
            grid.add(cell)
            if len(selected)>=k:break
        return selected
