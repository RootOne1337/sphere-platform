"""Build the closed-area comparison buffers on demand, with no second persistent atlas."""
from Field.niche_cl import *
from Field import horizon

CODE=r"""
#define N 192
inline float16 sum192(__local float16 *s,float16 x,int j){
    s[j]=x;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=96;k>=3;k/=2){
        if(j<k)s[j]+=s[j+k];
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    float16 r=(s[0]+s[1]+s[2]);
    barrier(CLK_LOCAL_MEM_FENCE);
    return r;
}
inline void whiten(float16 x,float16 ok,float16 inv,__local float16 *row,int j,int i,
  __global char16 *out,__global float *norm){
    float16 y=(x-sum192(row,x*ok,j)*inv)*ok;
    float16 var=sum192(row,y*y,j)*inv;
    float16 u=clamp(y*rsqrt(var+32.f),-2.6f,2.6f);
    char16 q=convert_char16_rte(u*46.f);
    out[i*N+j]=q;
    float16 v=convert_float16(q);
    float16 size=sum192(row,v*v,j);
    if(!j){
        float8 h=size.lo+size.hi;
        float4 m=h.lo+h.hi;
        norm[i]=rsqrt(m.x+m.y+m.z+m.w+80.f*46.f*46.f);
    }
}
__kernel void skyband(__global const uchar8 *packed,__constant const float *kernels,
  __global char16 *facade,__global char16 *structure,__global char16 *contrast,__global char16 *outline,
  __global float *nf,__global float *ns,__global float *nc,__global float *no,int start) {
    int j=get_local_id(0),i=start+get_group_id(0);
    uchar8 q=packed[i*N+j];
    float8 lo=convert_float8(q&(uchar8)15),hi=convert_float8(q>>4);
    float16 y;
    for(int k=0;k<8;k++){y[2*k]=lo[k];y[2*k+1]=hi[k];}
    float16 mask=select((float16)1.f,(float16)0.f,y>14.f);
    y*=14.f;
    __local float16 row[N];
    float16 inv=1.f/(sum192(row,mask,j)+.01f);
    row[j]=y;
    barrier(CLK_LOCAL_MEM_FENCE);
    float16 near=y*kernels[0],far=y*kernels[9];
    for(int k=1;k<=60;k++){
        float16 value=row[(j+k)%N]+row[(j+N-k)%N];
        if(k<=8)near+=value*kernels[k];
        far+=value*kernels[9+k];
    }
    float16 vertical=y*kernels[70];
    for(int t=0;t<16;t++)for(int k=1;k<=7;k++){
        vertical[t]+=(y[min(t+k,15)]+y[max(t-k,0)])*kernels[70+k];
    }
    barrier(CLK_LOCAL_MEM_FENCE);
    whiten(y-far,mask,inv,row,j,i,facade,nf);
    whiten(y-vertical,mask,inv,row,j,i,structure,ns);
    whiten(fabs(y-near),mask,inv,row,j,i,contrast,nc);
    whiten(near,mask,inv,row,j,i,outline,no);
}
"""
TYPES=('facade','structure','contrast','outline')
def gaussian(s):
    k=np.arange(1+int(s*4+.5))
    v=np.exp(-.5*(k/s)**2)
    return (v/(v[0]+2*v[1:].sum())).astype('f')

class FastRoof(Roof):
    def __init__(self,bank,check=False):
        t=time.perf_counter()
        self.ctx=bank.ctx;self.queue=bank.queue;self.kernel=bank.kernel
        scene=Niche();n=self.n=len(scene.eyes)
        self.eyes=scene.eyes;self.ids=scene.ids
        flags=cl.mem_flags
        self.out=cl.Buffer(self.ctx,flags.WRITE_ONLY,n*4);self.i=cl.Buffer(self.ctx,flags.WRITE_ONLY,n)
        self.query=cl.Buffer(self.ctx,flags.READ_ONLY,192*16*4)
        self.coef={k:np.empty(n,'f')for k in TYPES}
        self.model={k:cl.Buffer(self.ctx,flags.READ_WRITE,n*192*16)for k in TYPES}
        norm=[cl.Buffer(self.ctx,flags.WRITE_ONLY,n*4)for k in TYPES]
        filters=np.concatenate([gaussian(s)for s in (2.,15.,1.8)])
        def copy(a):
            return cl.Buffer(self.ctx,flags.READ_ONLY|flags.COPY_HOST_PTR,hostbuf=np.ascontiguousarray(a))
        if len(filters)!=78:raise ValueError('Filter size')
        data=copy(scene.raw);kernels=copy(filters)
        f=cl.Program(self.ctx,CODE).build(cache_dir=str(CACHE)).skyband
        for start in range(0,n,4096):
            f(self.queue,(min(4096,n-start)*192,),(192,),data,kernels,*self.model.values(),*norm,np.int32(start))
        for k,r in zip(TYPES,norm):
            cl.enqueue_copy(self.queue,self.coef[k],r)
            if not np.isfinite(self.coef[k]).all()or self.coef[k].min()<=0:raise ValueError('Invalid normalization')
        self.bytes=len(self.model)*n*192*16
        self.init=scale(time.perf_counter()-t)
        print('roof map fast',self.init,self.bytes,flush=True)
        if check:self.verify(scene)

    def verify(self,scene):
        evidence={}
        for start in [0,len(self.ids)//2,len(self.ids)-128]:
            for k,x in spherical(*scene.decode(slice(start,start+128)),small=True):
                expected=np.ascontiguousarray(np.rint(x.transpose(0,2,1)*46.),dtype='i1')
                actual=np.empty_like(expected)
                cl.enqueue_copy(self.queue,actual,self.model[k],src_offset=start*192*16)
                delta=abs(actual.astype(int)-expected)
                ref=1/np.sqrt((expected.astype('f')**2).sum((1,2))+80.*46**2)
                err=float(abs(ref/self.coef[k][start:start+128]-1).max())
                if delta.max()>1 or err>.0005:raise ValueError((k,delta.max(),err))
                evidence[f'{start}-{k}']=dict(checked=delta.size,ones=int((delta==1).sum()),relative=err)
        save('roof-check',dict(rows=len(self.ids),firstLoad=self.init,bytes=self.bytes,statistics=evidence))
        print('checked',sum(r['checked']for r in evidence.values()),'rounding',sum(r['ones']for r in evidence.values()))
if __name__=='__main__':FastRoof(horizon.Horizon(),True)
