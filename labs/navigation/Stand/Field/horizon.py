"""Rotation-invariant whole-map search using 16 elevations, concentrated near the horizon."""
from Field.rings import Hit,polar,cv2,cl
from Field.ray_bank import design,META,PACK,STRIDE,LOBES,BANDS
from Field import *
import hashlib

# Index strides are in azimuth-major order. One work-group exhausts all possible yaws.
CODE=r"""
#define N 192
#pragma OPENCL EXTENSION cl_khr_fp64 : enable
inline float reduce16(float16 a){
    float8 u=a.lo+a.hi;
    float4 v=u.lo+u.hi;
    return v.x+v.y+v.z+v.w;
}
inline double16 sum192(__local double16 *s,double16 val,int j){
    s[j]=val;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=96;k>=3;k/=2){
        if(j<k)s[j]+=s[j+k];
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    double16 r=(s[0]+s[1]+s[2]);
    barrier(CLK_LOCAL_MEM_FENCE);
    return r;
}
__kernel void build(__global const uchar8 *packed, __global char16 *bank, __global float *size, int offset){
    int j=get_local_id(0), idx=get_group_id(0), i=idx+offset;
    __local double16 row[N];
    uchar8 q=packed[idx*N+j];
    float8 lo=convert_float8(q&(uchar8)15),hi=convert_float8(q>>4);
    double16 y;
    for(int k=0;k<8;k++){y[2*k]=lo[k];y[2*k+1]=hi[k];}
    y=select(14.0*y,(double16)218.0,y>14.0);
    row[j]=y;
    barrier(CLK_LOCAL_MEM_FENCE);
#ifdef SPHERE_VERTICAL
    // Gaussian across azimuth, then the directional response on the nonuniform elevation grid.
    double16 smooth=0.;
    for(int k=-3;k<=3;k++) smooth+=row[(j+N+k)%N]*WG[k+3];
    barrier(CLK_LOCAL_MEM_FENCE);
    row[j]=smooth;
    barrier(CLK_LOCAL_MEM_FENCE);
    double16 dx=row[(j+N-1)%N]-row[(j+1)%N],dy=0.;
    for(int k=0;k<16;k++){
        dy[k]=G0[k]*smooth[max(0,k-1)]+G1[k]*smooth[k]+G2[k]*smooth[min(15,k+1)];
    }
    barrier(CLK_LOCAL_MEM_FENCE);
    y=dy*rsqrt(dx*dx+dy*dy+8.);
    double16 s=sum192(row,y,j);
    double16 v=fmax((double16)0.,sum192(row,y*y,j)*192.0-s*s);
    double noise=reduce16(convert_float16(sqrt(v)))*(.33/16.)+.192;
    double16 h=(192.0*y-s)/(sqrt(v)+noise);
#else
    y=y*17.0+4.0*(row[(j+1)%N]+row[(j+N-1)%N]);
    barrier(CLK_LOCAL_MEM_FENCE);
    // Accumulate the integer smoothing numerator before rounding. Narrow bands can put
    // many samples exactly at a half step, so float reductions can flip all of them.
    double16 s=sum192(row,y,j);
    double16 v=sum192(row,y*y,j)*192.0-s*s;
    double16 h=(192.0*y-s)/sqrt((double16)3893760000.0+v);
#endif
    char16 z=convert_char16_sat_rte(50.0*clamp(h,-2.5,2.5));
    bank[i*N+j]=z;
    float16 a=convert_float16(z)*.02f;
    float16 mag=convert_float16(sum192(row,convert_double16(a*a),j)*(1./192.));
    if(!j)size[i]=rsqrt(.075f+reduce16(mag)*.0625f);
}
__kernel void rotate(__global const char16 *bank, __constant const float16 *q,
                     __global float *scores, __global uchar *shift, int offset){
    int j=get_local_id(0), i=offset+get_group_id(0);
    __local char16 ring[384];
    ring[j]=ring[j+N]=bank[i*N+j];
    barrier(CLK_LOCAL_MEM_FENCE);
    float4 acc=0.f;
    #pragma unroll 4
    for(int k=0;k<N;k++){
        float16 a=convert_float16(ring[k+j])*q[k];
        acc+=a.s0123+a.s4567+a.s89ab+a.scdef;
    }
    float best=(acc.x+acc.y)+(acc.z+acc.w);
    __local float values[N];
    __local uchar arg[N];
    values[j]=best;arg[j]=j;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int n=96;n>=3;n/=2){
        if(j<n && values[j+n]>values[j]){
            values[j]=values[j+n];arg[j]=arg[j+n];
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(!j){
        int winner=values[1]>values[0]?1:0;
        if(values[2]>values[winner])winner=2;
        scores[i]=values[winner];shift[i]=arg[winner];
    }
}
"""

class Horizon:
    def __init__(self,diagnostic_limit=None,sky=218,*,prefix=''):
        start=time.perf_counter()
        if not isinstance(sky,int) or not 1<=sky<=255:raise ValueError('Invalid sky')
        self.sky=sky
        data,stamp=design()
        meta=read(META)
        if stamp!=meta['stamp']:raise RuntimeError('Unmatched survey')
        if not diagnostic_limit and (not meta['complete'] or meta['bytes']!=len(data['eyes'])*STRIDE or
                PACK.stat().st_size!=meta['bytes']):raise ValueError('Unfinished survey')
        self.preview=diagnostic_limit is not None
        self.count=len(data['eyes']) if not self.preview else min(int(diagnostic_limit),int(data['start'][len(meta['blocks'])]))
        self.eyes=data['eyes'][:self.count]
        dev=max((d for p in cl.get_platforms() for d in p.get_devices(cl.device_type.GPU)),
                key=lambda d:(not d.host_unified_memory,d.max_compute_units*d.max_clock_frequency))
        self.bytes=self.count*STRIDE*2
        if self.bytes>min(dev.global_mem_size*.38,dev.max_mem_alloc_size)or dev.max_work_group_size<192:raise RuntimeError('Incompatible device')
        if not dev.double_fp_config or dev.local_mem_size<24576:raise RuntimeError('FP64 required to decode cache')
        self.device=dev.name
        self.ctx=cl.Context([dev]);self.queue=cl.CommandQueue(self.ctx)
        program=cl.Program(self.ctx,prefix+CODE.replace('(double16)218.0',f'(double16){sky}.0')).build(cache_dir=str(CACHE))
        decode=cl.Kernel(program,'build')
        self.kernel=cl.Kernel(program,'rotate')
        flags=cl.mem_flags
        buffer=lambda size:cl.Buffer(self.ctx,flags.READ_WRITE,int(size))
        self.atlas=buffer(self.bytes);self.rot=buffer(self.count);self.result=buffer(self.count*4)
        self.query=buffer(LOBES*16*4)
        self.heading=np.empty(self.count,'u1');self.score=np.empty(self.count,'f')
        self.factor=np.empty(self.count,'f');factor=buffer(self.count*4)
        chunk=16384
        buf=buffer(STRIDE*chunk)
        checksum=hashlib.sha256()
        with PACK.open('rb') as f:
            for j in range(0,self.count,chunk):
                m=min(chunk,self.count-j)
                frame=f.read(m*STRIDE)
                if len(frame)!=m*STRIDE:raise IOError('Truncated polar index')
                checksum.update(frame)
                cl.enqueue_copy(self.queue,buf,frame)
                decode(self.queue,(m*LOBES,),(LOBES,),buf,self.atlas,factor,np.int32(j))
        if not self.preview and checksum.hexdigest()!=meta['sha256']:raise ValueError('Invalid cache hash')
        cl.enqueue_copy(self.queue,self.factor,factor)
        if not np.isfinite(self.factor).all()or self.factor.min()<.38 or self.factor.max()>3.652:raise ValueError('Invalid normalization')
        self.init=scale(time.perf_counter()-start)
        print('horizon',self.device,self.count,'ready',self.init,'s',flush=True)

    def evaluate(self,q):
        if q.shape!=(LOBES,16)or q.dtype!=np.float32 or not q.flags.c_contiguous or not np.isfinite(q).all():
            raise ValueError('Invalid query')
        cl.enqueue_copy(self.queue,self.query,q)
        chunk=65536
        for j in range(0,self.count,chunk):
            n=min(chunk,self.count-j)
            self.kernel(self.queue,(n*LOBES,),(LOBES,),self.atlas,self.query,self.result,self.rot,np.int32(j))
        cl.enqueue_copy(self.queue,self.score,self.result)
        cl.enqueue_copy(self.queue,self.heading,self.rot)
        bound=126*abs(q).sum()+1.e-6
        if self.heading.max()>=LOBES or not np.isfinite(self.score).all()or abs(self.score).max()>bound:raise ValueError('Invalid search result')
        return self.score

    def select(self,scores,k=64,radius=4.):
        if self.preview:raise ValueError('Incomplete map must not be used to localise')
        m=min(10*k,self.count)
        order=np.argpartition(scores,-m)[-m:]
        chosen=[];seen=set()
        for i in order[np.argsort(-scores[order])]:
            u=self.eyes[i];cell=tuple(np.floor(u/[radius,radius,.58*radius]).astype('i4'))
            if cell in seen:continue
            seen.add(cell)
            chosen.append(Hit(int(i),u.tolist(),angle(int(self.heading[i])*math.tau/LOBES),float(scores[i])))
            if len(chosen)==k:break
        return chosen

def descriptor(y,mask,weights):
    def average(data):
        return (mask*data).sum(1,keepdims=True)/mask.sum(1,keepdims=True).clip(1)
    x=(y-average(y))*mask
    softness=max(4.,np.std(x)*.39)
    n=np.clip(x/np.sqrt(average(x*x)+softness**2),-2.5,2.5)
    return np.ascontiguousarray((n.T*np.array(weights))/(LOBES*50.*sum(weights)),dtype='f')

def signatures(sweep):
    coarse=[cv2.GaussianBlur(im,(0,0),2.65)for im in sweep.images]
    pixel,ok=polar(coarse,sweep.angles,sweep.pitch,LOBES,BANDS)
    if ok.mean()<.74:raise ValueError('Incomplete horizon')
    rgb=pixel.astype(float)
    y=rgb@[.3,.55,.15]
    weights=[.63,.8,1.,1.15,1.3,1.32,1.27,1.2,1.1,1.06,1.03,1.,.98,.92,.79,.64]
    yield 'lum',descriptor(y,ok,weights)
    sample=rgb[:5][ok[:5]]
    if not len(sample):return
    keys,counts=np.unique(np.rint(sample/7).astype(int),return_counts=True,axis=0)
    sky=keys[counts.argmax()]*7
    residual=np.linalg.norm(rgb-sky,axis=2)
    likelihood=np.exp(-.5*(residual/12.)**2)
    likelihood[BANDS<0]=0
    corrected=y+.77*(np.maximum(122.,np.percentile(y,98)*1.6)-y)*likelihood
    yield 'sky',descriptor(corrected,ok,weights)

def pool(bank,sweep,k=64):
    heads={}
    for channel,desc in signatures(sweep):
        raw=bank.evaluate(desc)
        heads[channel]=bank.select(raw,k,4.)
        heads[channel+'N']=bank.select(raw*bank.factor,k,4.)
    return heads
