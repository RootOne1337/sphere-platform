"""Second pass over full color and range. Test locations between coarse 4 m stations.
Never load the full RGB-D atlas from disk into VRAM. One bounded batch is transient.
"""
from Field.wide_pool import *
from scipy.spatial import cKDTree
from scipy.ndimage import gaussian_filter1d
from Field.rings import cl

CODE=r"""
#define N 1152
#define STRIDE 864
// A query consists of 16 samples per 5 degree interval. Compare six elevations above
// and below the horizon at 64 possible heading offsets around each proposed bearing.
__kernel void correlate(__global const ushort *color, __global const ushort *depth,
    __global const float4 *panorama,__global const int *station,__global const int *heading,
    __global float4 *score, __global int4 *direction,int start) {
    int b=get_group_id(0)+start,j=get_local_id(0),idx=station[b]*STRIDE;
    int a=(heading[b]+j-32+N)%N;
    __local float4 reference[576];
    __local float weights[576];
    // Small local and larger horizontal scales have different roles on long walls.
    for(int u=j;u<576;u+=64){
        int row=2+u/72,col=u%72,beg=idx+row*72;
        float3 rgb=0.f;
        float s=0.f,y=0.f,y2=0.f;
        for(int q=-3;q<=3;q++){
            int i=beg+(col+q+72)%72;
            int word=color[i],d=depth[i];
            float3 pixel=(float3)((word>>11)*8.23f,((word>>5)&63)*4.05f,(word&31)*8.23f);
            float lum=dot(pixel,(float3)(.30f,.55f,.15f));
            float w=d ? (q?1.f:2.f) : 0.f;
            y+=w*lum;y2+=w*lum*lum;s+=w;
            if(!q)rgb=pixel;
        }
        float lum=dot(rgb,(float3)(.30f,.55f,.15f));
        float av=y/fmax(s,1.f);
        float hp=clamp((lum-av)*rsqrt(fmax(y2/fmax(s,1.f)-av*av,0.f)+49.f),-2.f,2.f);
        int d=depth[beg+col];
        float w=(!d||d<135||d>14000||s<3.f)?0.f:(d<360?.39f:(d<700?.70f:1.f));
        float3 chrom=(rgb-lum)/(lum+45.f);
        reference[u]=(float4)(lum*.008f,hp,chrom.x,chrom.z);
        weights[u]=w;
    }
    barrier(CLK_LOCAL_MEM_FENCE);
    float4 xy=0.f,aa=0.f,bb=0.f,ma=0.f,mb=0.f;
    float sum=0.f,regularity=0.f;
    for(int u=0;u<576;u++) {
        int col=(u%72)*16-a;col+=col<0?N:0;
        float4 live=panorama[(u/72)*N+col],ref=reference[u];
        float w=live.x<0.f?0.f:weights[u];
        xy+=w*ref*live;aa+=w*ref*ref;bb+=w*live*live;
        ma+=w*ref;mb+=w*live;
        sum+=w;
    }
    float inv=1.f/fmax(sum,1.f);
    float4 n=xy-ma*mb*inv;
    float4 floor=(float4)(.83f,10.f,.75f,.75f);
    float4 lhs=fmax(aa-ma*ma*inv,0.f)+floor;
    float4 rhs=fmax(bb-mb*mb*inv,0.f)+floor;
    float4 corr=n*rsqrt(lhs*rhs);
    float4 sc=(float4)(corr.x,corr.y,.55f*corr.y+.25f*corr.x+.1f*(corr.z+corr.w),.5f*(corr.z+corr.w));
    sc=select(sc,(float4)(-1.f),(int4)(sum<41.f?-1:0));
    __local float4 vals[64];__local int4 az[64];
    vals[j]=sc;az[j]=(int4)(a);
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=32;k>0;k/=2){
        if(j<k){
            int4 win=vals[j+k]>vals[j];
            az[j]=select(az[j],az[j+k],win);
            vals[j]=select(vals[j],vals[j+k],win);
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(!j){score[b]=vals[0];direction[b]=az[0];}
}
"""
def prepare_query(sweep):
    levels=np.linspace(.78,-.9,12)[2:10]
    rgb,mask=polar(sweep.images,sweep.angles,sweep.pitch,1152,levels)
    y=rgb@np.array([.30,.55,.15],dtype='f')
    def avg(a):
        return gaussian_filter1d(a,23.,axis=1,mode='wrap')
    mu=avg(y)
    z=np.clip((y-mu)/np.sqrt((avg(y*y)-mu*mu).clip(0)+16.),-2.,2.)
    col=(rgb-y[...,None])/(y[...,None]+45.)
    out=np.stack([y*.008,z,col[:,:,0],col[:,:,2]],2).astype('f')
    out[~mask]=-1.
    return out

def pools(wide,closed=None,n=100):
    parts=[wide[k][:n]for k in ('qlum','qsky','hlum','hedges','hsky','nedges','nlow','htint')]
    if closed is not None:parts.extend(closed[k][:n]for k in ('structure','outline','contrast','facade'))
    return np.concatenate(parts)

class ColorMap:
    def prepare(self):pass
    def fetch(self,used):
        return self.color[used],self.depth[used]
    def __init__(self,eyes=None,context=None):
        self.eyes=np.load(WORLD/'positions.npz')['eyes']if eyes is None else eyes
        self.color=np.load(WORLD/'world-rgb565.npy',mmap_mode='r')
        self.depth=np.load(WORLD/'world-depth-cm.npy',mmap_mode='r')
        if self.color.shape!=self.depth.shape or self.color.shape!=(len(self.eyes),12,72):raise ValueError('Station count mismatch')
        self.prepare()
        self.tree=cKDTree(self.eyes)
        if context is None:
            dev=max((d for p in cl.get_platforms() for d in p.get_devices(cl.device_type.GPU)),
                key=lambda d:(not d.host_unified_memory,d.max_compute_units*d.max_clock_frequency))
            context=cl.Context([dev])
        self.ctx=context;self.queue=cl.CommandQueue(context)
        self.kernel=cl.Program(self.ctx,CODE).build(cache_dir=str(CACHE)).correlate
    def locate(self,proposals,sweep,k=28,extra=False,*,return_samples=False):
        tick=time.perf_counter()
        if len(proposals)>3200:raise ValueError('Pool too large')
        dist,idx=self.tree.query(proposals[:,:3],k=k,distance_upper_bound=5.8)
        valid=dist<5.8
        station=idx[valid]
        directions=np.broadcast_to(proposals[:,3,None],idx.shape)[valid]
        q=np.rint(directions*1152/math.tau).astype('i4')%1152
        if extra:
            station=np.tile(station,2)
            q=np.r_[q,(q+576)%1152]
        code=station*32+((q+28)//56)%21
        unique=np.unique(code,return_index=True)[1]
        station=station[unique];q=q[unique]
        if not len(station):raise ValueError('No support')
        used,ids=np.unique(station,return_inverse=True)
        pan=prepare_query(sweep)
        before=time.perf_counter()
        color,depth=self.fetch(used)
        mem=time.perf_counter()
        def copy(a):return cl.Buffer(self.ctx,cl.mem_flags.READ_ONLY|cl.mem_flags.COPY_HOST_PTR,hostbuf=np.ascontiguousarray(a))
        inp=list(map(copy,[color,depth,pan,ids.astype('i4'),q.astype('i4')]))
        results=np.empty((len(station),4),'f');head=np.empty_like(results,dtype='i4')
        out=[cl.Buffer(self.ctx,cl.mem_flags.WRITE_ONLY,a.nbytes)for a in (results,head)]
        for j in range(0,len(ids),4096):
            count=min(4096,len(ids)-j)
            self.kernel(self.queue,(count*64,),(64,),*inp,*out,np.int32(j))
        cl.enqueue_copy(self.queue,results,out[0]);cl.enqueue_copy(self.queue,head,out[1])
        if not np.isfinite(results).all()or abs(results).max()>1.001 or head.min()<0 or head.max()>=1152:raise ValueError('Corrupt score')
        all_results={}
        for i,key in enumerate(['global','contrast','combined','color']):
            order=np.argsort(-results[:,i])[:300]
            eye=self.eyes[station[order]]
            all_results[key]=np.c_[eye,head[order,i]*math.tau/1152,results[order,i],station[order]].astype('f')
        times=dict(count=len(used),directions=len(station),prepare=scale(before-tick),read=scale(mem-before),
             compare=scale(time.perf_counter()-mem),total=scale(time.perf_counter()-tick))
        if return_samples:return all_results,times,(used,color,depth)
        return all_results,times

def offline(tag='unseen',n=140):
    bank=ColorMap()
    trace=[]
    for name,batch in data(tag):
        f=CACHE/f'wide-{tag}-{name}.npz'
        if not f.exists():continue
        g=CACHE/f'closed-{tag}-{name}.npz'
        pts=pools(np.load(f),np.load(g)if g.exists()else None,n)
        out,t=bank.locate(pts,calibrate(batch,tag))
        print(name,t['count'],t['read'],t['compare'],t['total'],flush=True)
        np.savez_compressed(CACHE/f'color-{tag}-{name}.npz',**out)
        trace.append(dict(id=name,**t))
    write(CACHE/f'color-{tag}-cost.json',trace)
    review(tag)
def review(tag):
    a=labels(tag)
    for n,r in a.items():
        p=CACHE/f'color-{tag}-{n}.npz'
        if not p.exists():continue
        rows=[]
        for key,y in np.load(p).items():
            match=(np.linalg.norm(y[:,:3]-r['pos'],axis=1)<4.)&(abs((y[:,3]-r['yaw']+math.pi)%math.tau-math.pi)<.08)
            ranks=np.flatnonzero(match)
            rows.append(str(1+ranks[0])if len(ranks)else '-')
        print(n,*rows,flush=True)
if __name__=='__main__':offline(*sys.argv[1:])
