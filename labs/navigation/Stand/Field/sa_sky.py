"""One immutable 4-bit panorama grid and per-elevation statistics for multiple sky hypotheses.
Normalization is done in a bounded working tile before the rotation pass. No extra panorama reads.
"""
from Field.sa_packed import Packed
from Field.horizon import *

def kernels(sky):
    if not isinstance(sky,int)or sky<1 or sky>255:raise ValueError('Bad sky')
    code=CODE.replace('(double16)218.0',f'(double16){sky}.0')
    before,rotate=code.split('__kernel void rotate(')
    if before.count('packed[idx*N+j]')!=1 or before.count('bank[i*N+j]=z;')!=1 or rotate.count('bank[i*N+j]')!=1:
        raise ValueError('Unexpected polar kernel definition')
    before=before.replace('__global char16 *bank,','__global int16 *sums, __global double16 *denom,').replace('packed[idx*N+j]','packed[i*N+j]')
    before=before.replace('bank[i*N+j]=z;', '''if(!j){sums[i]=convert_int16_rte(s);denom[i]=1./sqrt((double16)3893760000.0+v);}''')
    decoder=r"""
__kernel void packed_rotate(__global const uchar8 *packed, __global char16 *tile, int offset,
                     __global const int16 *sums, __global const double16 *denom){
    int j=get_local_id(0), i=offset+get_group_id(0);
    uchar8 p=packed[i*N+j];
    ushort8 a=convert_ushort8(p&(uchar8)15),b=convert_ushort8(p>>4);
    ushort16 y;
    for(int k=0;k<8;k++){y[k*2]=a[k];y[k*2+1]=b[k];}
    y=select(y*(ushort16)14,(ushort16)SKYVAL,y>(ushort16)14);
    __local ushort16 buf[N];
    buf[j]=y;
    barrier(CLK_LOCAL_MEM_FENCE);
    ushort16 value=y*(ushort16)17+(ushort16)4*(buf[(j+1)%N]+buf[(j+N-1)%N]);
    int16 delta=convert_int16(value)*192-sums[i];
    double16 h=convert_double16(delta)*denom[i];
    char16 z=convert_char16_sat_rte(50.0*clamp(h,-2.5,2.5));
    tile[get_group_id(0)*N+j]=z;
}
"""
    base='__kernel void rotate('+rotate
    return before+decoder.replace('SKYVAL',str(sky))+base.replace('bank[i*N+j]','bank[get_group_id(0)*N+j]')

class Sky:
    select=Horizon.select
    def __init__(self,shared,sky):
        self.shared=shared;self.eyes=shared.eyes;self.count=shared.count
        self.ctx=shared.ctx;self.queue=shared.queue;self.preview=shared.preview
        self.sky=sky;self.device=shared.device
        program=cl.Program(self.ctx,kernels(sky)).build(cache_dir=str(CACHE))
        self.convert=cl.Kernel(program,'packed_rotate')
        self.rotate=cl.Kernel(program,'rotate')
        decode=cl.Kernel(program,'build')
        self.bytes=self.count*(16*12+5)+LOBES*16*4
        def buffer(n):return cl.Buffer(self.ctx,cl.mem_flags.READ_WRITE,n)
        self.sums=buffer(self.count*64);self.denom=buffer(self.count*128)
        self.query=buffer(LOBES*16*4);modifier=buffer(self.count*4)
        self.rot=buffer(self.count);self.result=buffer(self.count*4)
        self.factor=np.empty(self.count,'f')
        self.score=np.empty(self.count,'f');self.heading=np.empty(self.count,'u1')
        with shared.mutex:
            for i in range(0,self.count,shared.tile):
                shape=(min(shared.tile,self.count-i)*LOBES,)
                decode(self.queue,shape,(LOBES,),shared.data,self.sums,self.denom,modifier,np.int32(i))
            cl.enqueue_copy(self.queue,self.factor,modifier)
        if not np.isfinite(self.factor).all()or self.factor.min()<.38 or self.factor.max()>3.652:raise ValueError('Invalid normalization')
    def evaluate(self,q):
        if q.shape!=(LOBES,16)or q.dtype!=np.float32 or not q.flags.c_contiguous or not np.isfinite(q).all():
            raise ValueError('Invalid query')
        b=self.shared
        with b.mutex:
            cl.enqueue_copy(self.queue,self.query,q)
            for i in range(0,self.count,b.tile):
                shape=(min(b.tile,self.count-i)*LOBES,)
                self.convert(self.queue,shape,(LOBES,),b.data,b.scratch,np.int32(i),self.sums,self.denom)
                self.rotate(self.queue,shape,(LOBES,),b.scratch,self.query,self.result,self.rot,np.int32(i))
            cl.enqueue_copy(self.queue,self.score,self.result)
            cl.enqueue_copy(self.queue,self.heading,self.rot)
        if self.heading.max()>=LOBES or not np.isfinite(self.score).all()or abs(self.score).max()>126*abs(q).sum()+1.e-6:
            raise ValueError('Invalid response')
        return self.score

def validate(full):
    from Field.sa_exposure import raw_sweep,packet,exposures
    rows=[]
    queries=[dict(exposures(raw_sweep(*packet(name),1)[0]))[k]for k,name in [('grain','district-16'),('horizontal','district-04'),('edged','district-06')]]
    n=None if full else 54833
    b=Packed(n)
    total=b.bytes
    for sky in (218,127,72):
        old=Horizon(n,sky)
        tic=time.perf_counter();new=Sky(b,sky);init=scale(time.perf_counter()-tic)
        total+=new.bytes
        for j,q in enumerate(queries):
            t=time.perf_counter();a=old.evaluate(q);x=scale(time.perf_counter()-t)
            t=time.perf_counter();c=new.evaluate(q);y=scale(time.perf_counter()-t)
            delta=np.max(abs(c-a));factor=np.max(abs(old.factor-new.factor));changed=np.count_nonzero(new.heading!=old.heading)
            print(sky,j,x,y,float(delta),float(factor),int(changed),flush=True)
            rows.append(dict(sky=sky,query=j,original=x,compressed=y,score=float(delta),norm=float(factor),different=int(changed),init=init))
            if changed or delta>2.e-6 or factor>2.e-6:raise RuntimeError('Non-equivalent projections')
        del old,new
    if full:save('sa-sky-scale',dict(stations=b.count,compressed=total,original=b.count*STRIDE*6,comparisons=rows))
if __name__=='__main__':validate('--full'in sys.argv)
