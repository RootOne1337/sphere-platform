"""Second-stage parallax on measured map rays.
Search over xyz and yaw is bounded. Each work group owns a single reference
and a grid of hypotheses, without retaining diagnostic images or full geometry.
"""
from Field.neighborhood import *
from scipy.ndimage import gaussian_filter
AZ=1152
SPAN=2*math.pi/AZ
TOP=114
ROWS=282
LAT=(TOP-np.arange(ROWS))*SPAN
VERSION='rgbd-r2'
PROGRAM=r"""
#define N 1152
#define TOP 114
#define HEIGHT 282
#define FX 183.34649444f
#define FREQ 0.005454153912f
#define PI 3.14159265359f
constant sampler_t sample_scene = CLK_NORMALIZED_COORDS_FALSE|CLK_ADDRESS_CLAMP_TO_EDGE|CLK_FILTER_NEAREST;
inline float4 sample_rgb(read_only image2d_t image,float col,float row){
    // Interpolate explicitly. Fixed precision in a hardware sampler flips a
    // validity test on rays near the edge of a visible sector on some GPUs.
    int u=(int)floor(col)+1,v=(int)floor(row);
    float x=col-floor(col),y=row-floor(row);
    float4 a=read_imagef(image,sample_scene,(int2)(u,v));
    float4 b=read_imagef(image,sample_scene,(int2)(u+1,v));
    float4 c=read_imagef(image,sample_scene,(int2)(u,v+1));
    float4 d=read_imagef(image,sample_scene,(int2)(u+1,v+1));
    return mix(mix(a,b,x),mix(c,d,x),y);
}
// The observed image includes a one-column margin to support wraparound.
__kernel void optimize(__global const float4 *pt,__global const float4 *ref,__global const float *weight,
       __global const int *station,__global const float4 *seed,__global const float *heading,
       __global const float4 *delta,read_only image2d_t image,__global float4 *scores,int first,int options,int samples) {
    int t=get_group_id(0)+first,g=t/options,j=get_local_id(0);
    float4 p=seed[g]+delta[t%options];
    float theta=heading[g]+p.w;
    float4 cross=0.f,aa=0.f,bb=0.f,suma=0.f,sumb=0.f;
    float n=0.f;
    int start=station[g]*samples;
    for(int u=j;u<samples;u+=64){
        float4 xyz=pt[start+u];
        float3 v=xyz.xyz-p.xyz;
        float dist=native_sqrt(dot(v.xy,v.xy));
        float a=atan2(v.y,v.x)-theta;
        float row=TOP-atan2(v.z,dist)*FX;
        float col=a*FX;
        col-=floor(col*(1.f/N))*N;
        float4 x=ref[start+u];
        float4 y=sample_rgb(image,col,row);
        float w=weight[start+u];
        w=select(w,0.f,(int)-(row<1.f||row>=HEIGHT-1.f||dist<.65f||y.x<0.f));
        cross+=w*x*y;
        aa+=w*x*x;
        bb+=w*y*y;
        suma+=w*x;sumb+=w*y;n+=w;
    }
    __local float4 sum0[64],sum1[64],sum2[64],sum3[64],sum4[64];
    __local float pop[64];
    sum0[j]=cross;sum1[j]=aa;sum2[j]=bb;sum3[j]=suma;sum4[j]=sumb;pop[j]=n;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=32;k>0;k/=2){
        if(j<k){
            sum0[j]+=sum0[j+k];sum1[j]+=sum1[j+k];sum2[j]+=sum2[j+k];
            sum3[j]+=sum3[j+k];sum4[j]+=sum4[j+k];pop[j]+=pop[j+k];
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(!j){
        float inv=1.f/fmax(pop[0],1.f);
        float4 num=sum0[0]-sum3[0]*sum4[0]*inv;
        float4 bias=(float4)(.57f,8.f,.48f,.48f);
        float4 lhs=fmax(sum1[0]-sum3[0]*sum3[0]*inv,0.f)+bias;
        float4 rhs=fmax(sum2[0]-sum4[0]*sum4[0]*inv,0.f)+bias;
        float4 r=num*rsqrt(lhs*rhs);
        scores[t]=(pop[0]<38.f)?(float4)(-1.f):r;
    }
}
"""

def sensor_map(sweep):
    rgb,mask=polar(sweep.images,sweep.angles,sweep.pitch,AZ,LAT)
    y=rgb@np.array([.30,.55,.15],dtype='f')
    def avg(a):
        return gaussian_filter(a,(6.,7.),mode=('nearest','wrap'))
    mu=avg(y)
    z=np.clip((y-mu)/np.sqrt((avg(y*y)-mu*mu).clip(0)+14.),-2.,2.)
    col=(rgb-y[...,None])/(y[...,None]+45.)
    out=np.stack([y*.008,z,col[:,:,0],col[:,:,2]],2).astype('f')
    out[~mask]=-1.
    return np.ascontiguousarray(out[:,np.arange(-1,AZ+1)%AZ,:])

def arrays(color,depth):
    dep=depth[:,2:10,:].astype('f')*.01
    bit=color[:,2:10,:]
    rgb=np.stack([((bit>>11)&31)*8.23,((bit>>5)&63)*4.05,(bit&31)*8.23],3).astype('f')
    y=rgb@np.array([.30,.55,.15],dtype='f')
    col=(rgb-y[...,None])/(y[...,None]+45.)
    valid=(dep>1.3)&(dep<135.)
    def avg(x):return gaussian_filter1d(x,1.48,axis=2,mode='wrap')
    norm=avg(valid.astype('f'))
    mu=avg(y*valid)/norm.clip(.01)
    z=np.clip((y-mu)/np.sqrt((avg(y*y*valid)/norm.clip(.01)-mu*mu).clip(0)+40.),-2.,2.)
    ref=np.stack([y*.008,z,col[:,:,:,0],col[:,:,:,2]],3).reshape(len(dep),-1,4).astype('f')
    pitch=np.linspace(.78,-.9,12)[2:10]
    a,b=np.meshgrid(np.arange(72)*math.tau/72,pitch)
    vec=np.stack([np.cos(b)*np.cos(a),np.cos(b)*np.sin(a),np.sin(b),np.ones_like(a)],2).astype('f')
    pt=(dep[...,None]*vec).reshape(len(dep),-1,4)
    weight=(valid*(norm>.37)*np.where(dep<3.6,.47,np.where(dep<7.,.80,1.))).reshape(len(dep),-1).astype('f')
    return pt,ref,weight

def grid(r,d,vertical,dz,turn,yaw):
    z=[np.arange(-n,n+1,dtype='f')*k for n,k in [(r,d),(r,d),(vertical,dz),(turn,yaw)]]
    return np.stack(np.meshgrid(*z,indexing='ij'),axis=-1).reshape(-1,4)

def affinity(s):
    return s@[.21,.48,.155,.155]

class Reproject:
    def __init__(self,color,depth,ctx=None):
        self.color=color;self.depth=depth
        if ctx is None:
            dev=max((d for p in cl.get_platforms() for d in p.get_devices(cl.device_type.GPU)),
                key=lambda d:(not d.host_unified_memory,d.max_compute_units*d.max_clock_frequency))
            ctx=cl.Context([dev])
        self.ctx=ctx;self.queue=cl.CommandQueue(ctx)
        self.kernel=cl.Program(self.ctx,PROGRAM).build(cache_dir=str(CACHE)).optimize
    def copy(self,a):
        return cl.Buffer(self.ctx,cl.mem_flags.READ_ONLY|cl.mem_flags.COPY_HOST_PTR,hostbuf=np.ascontiguousarray(a))
    def solve(self,proposals,sweep,*,extra=False,observer=None,samples=None,beam=(112,40,40),stencil=None):
        if not (0<len(proposals)<=2400):raise ValueError('Bad pool')
        start=time.perf_counter()
        used,ids=np.unique(proposals[:,5].astype(int),return_inverse=True)
        if samples is None:pts,ref,w=arrays(self.color[used],self.depth[used])
        else:
            lookup,colors,depths=samples
            loc=np.searchsorted(lookup,used)
            if not np.array_equal(lookup[loc],used):raise ValueError('Observation not in local pool')
            pts,ref,w=arrays(colors[loc],depths[loc])
        obs=sensor_map(sweep)
        im=cl.create_image(self.ctx,cl.mem_flags.READ_ONLY|cl.mem_flags.COPY_HOST_PTR,
            cl.ImageFormat(cl.channel_order.RGBA,cl.channel_type.FLOAT),shape=(AZ+2,ROWS),hostbuf=obs)
        data=[self.copy(a)for a in (pts,ref,w)]
        proposals=proposals.copy()
        p=np.zeros((len(proposals),4),'f')
        stages=[];times=[scale(time.perf_counter()-start)]
        phases=[grid(2,.38,1,.165,3,.011),grid(2,.152,2,.073,3,.0045),grid(2,.055,2,.029,2,.0023)]
        if extra:phases.insert(0,grid(1,.96,1,.20,3,.023))
        if stencil is not None:phases=stencil
        for index,step in enumerate(phases):
            begin=time.perf_counter()
            n=len(step);m=len(proposals)*n
            result=np.empty((m,4),'f')
            buf=cl.Buffer(self.ctx,cl.mem_flags.WRITE_ONLY,result.nbytes)
            inputs=[self.copy(a)for a in [ids.astype('i4'),p,proposals[:,3].astype('f'),step]]
            for j in range(0,m,40000):
                self.kernel(self.queue,(min(40000,m-j)*64,),(64,),*data,*inputs,im,buf,np.int32(j),np.int32(n),np.int32(pts.shape[1]))
            cl.enqueue_copy(self.queue,result,buf)
            if not np.isfinite(result).all()or abs(result).max()>1.001:raise ValueError('Corrupt correlation')
            if observer is not None:observer(pts,ref,w,ids,p,proposals[:,3],step,obs,result.reshape(len(p),n,4))
            raw=affinity(result)
            best=np.argmax(raw.reshape(-1,n),axis=1)
            opt=np.arange(len(p))*n+best
            p=p+step[best]
            order=np.argsort(-raw[opt])
            if index<len(phases)-1:order=order[:beam[min(index,len(beam)-1)]]
            ids=ids[order];p=p[order];proposals=proposals[order]
            updated=proposals.copy()
            updated[:,:4]+=p;updated[:,4]=raw[opt[order]]
            stages.append(np.c_[updated,result[opt[order]]])
            times.append(scale(time.perf_counter()-begin))
        times.append(scale(time.perf_counter()-start))
        return stages,times

def pool(color,n=80):
    candidates=np.stack([color[k][:n]for k in ('combined','color','contrast','global')],axis=1).reshape(-1,6)
    marker=candidates[:,5].astype('i8')*200+np.rint(candidates[:,3]*12).astype('i8')
    return candidates[np.sort(np.unique(marker,return_index=True)[1])]

def offline_reprojection(tag='unseen',mode='base'):
    solver=Reproject(*[np.load(WORLD/f'world-{s}.npy',mmap_mode='r')for s in ('rgb565','depth-cm')])
    times={}
    for name,batch in data(tag):
        f=CACHE/f'color-{tag}-{name}.npz'
        if not f.exists():continue
        proposals=pool(np.load(f),130)
        stages,t=solver.solve(proposals,calibrate(batch,tag),extra=mode=='wide')
        times[name]=t
        print(name,len(proposals),t,scale(stages[-1][0,4]),flush=True)
        np.savez_compressed(CACHE/f'parallax-{mode}-{tag}-{name}.npz',**{f'iter{i}':v for i,v in enumerate(stages)})
    write(CACHE/f'parallax-{mode}-{tag}-cost.json',times)
    review_reprojection(tag,mode)

def review_reprojection(tag,mode='base'):
    a=labels(tag)
    for k,q in a.items():
        f=CACHE/f'parallax-{mode}-{tag}-{k}.npz'
        if not f.exists():continue
        r=np.load(f);x=r[r.files[-1]]
        d=np.linalg.norm(x[:,:3]-q['pos'],axis=1)
        g=np.abs((x[:,3]-q['yaw']+math.pi)%math.tau-math.pi)
        nearby=np.flatnonzero((d<1.)&(g<.025))
        j=nearby[0]if len(nearby)else d.argmin()
        print(k,int(j+1),round(float(d[j]),2),round(float(g[j]),3),round(float(d[0]),2),scale(x[0,4]),flush=True)
if __name__=='__main__':offline_reprojection(*sys.argv[1:])
