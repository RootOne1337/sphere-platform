"""Diagnostic geometric voting for real footage. All station positions remain eligible.
A keypoint votes only when its measured ray agrees with a physical point elevation.
"""
from Field.votes import cached
from Field.survey_grid import GRID
from Field.rings import Hit,cl
from Field import *
from dataclasses import asdict
from scipy.spatial import cKDTree
SOURCE_CODE=r"""
#define N 128
__kernel void collect(__global const float4 *eyes,__global const int *cells,
  __global const int *offsets,__global const int *links,__global const float8 *evidence,
  __global float *values,__global float *headings, int start){
    int i=get_group_id(0)+start,j=get_local_id(0);
    float4 p=eyes[i];
    int first=offsets[cells[i]],last=offsets[cells[i]+1];
    __local uint votes[N],counts[N],directions[N];
    __local float score[64],azimuth[64];
    votes[j]=votes[j+64]=0;
    counts[j]=counts[j+64]=0;
    directions[j]=directions[j+64]=0;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=first+j;k<last;k+=64){
        float8 a=evidence[links[k]];
        float3 v=a.xyz-p.xyz;
        float d2=dot(v,v);
        if(d2<4.f || d2>25600.f)continue;
        float inv=rsqrt(d2),tol=.016f+1.12f*inv;
        float dz=(v.z*inv-a.s3)/tol;
        if(fabs(dz)>1.65f)continue;
        float az=atan2(v.y,v.x)-a.s4;
        float b=az*20.3718327f;
        int idx=convert_int_rte(b);
        float frac=b-idx;
        int r=clamp(convert_int_rte(50.f*inv),1,4);
        for(int s=-r;s<=r;s++){
            uint u=(idx+s)&127;
            float diff=(s-frac)*.049087385f/(.024f+1.29f*inv);
            float e2=diff*diff+dz*dz;
            if(e2>3.f)continue;
            uint mass=convert_uint_rte(a.s5*9500.f/(1.f+e2));
            atomic_add(&votes[u],mass);
            atomic_or(&counts[u],1u<<((int)a.s6&31));
            atomic_or(&directions[u],1u<<((int)a.s7&31));
        }
    }
    barrier(CLK_LOCAL_MEM_FENCE);
    float best=0.f;int chosen=0;
    for(int k=j;k<N;k+=64){
        float support=(float)popcount(directions[k]);
        float n=(float)popcount(counts[k]);
        float v=sqrt((float)votes[k]*n)*min(1.f,.10f+.19f*support);
        if(v>best){best=v;chosen=k;}
    }
    score[j]=best;azimuth[j]=chosen*.049087385f;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=32;k;k>>=1){
        if(j<k && score[j+k]>score[j]){
            score[j]=score[j+k];azimuth[j]=azimuth[j+k];
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(!j){values[i]=score[0];headings[i]=azimuth[0];}
}
"""

class GridVotes:
    def __init__(self):
        d=max((d for p in cl.get_platforms() for d in p.get_devices(cl.device_type.GPU)),
            key=lambda d:(not d.host_unified_memory,d.max_compute_units*d.max_clock_frequency))
        self.ctx=cl.Context([d]);self.queue=cl.CommandQueue(self.ctx)
        self.kernel=cl.Program(self.ctx,SOURCE_CODE).build(cache_dir=str(CACHE)).collect
        self.xyz=np.load(GRID)['eyes'];x=self.xyz
        self.cells,reverse=np.unique(np.floor(x[:,:2]/64),axis=0,return_inverse=True)
        self.pts=self.copy(np.c_[x,np.ones(len(x),dtype='f')])
        self.region=self.copy(reverse.astype('i4'))
        self.n=len(x)
        self.values=cl.Buffer(self.ctx,cl.mem_flags.WRITE_ONLY,self.n*4)
        self.headings=cl.Buffer(self.ctx,cl.mem_flags.WRITE_ONLY,self.n*4)
    def copy(self,a):
        return cl.Buffer(self.ctx,cl.mem_flags.READ_ONLY|cl.mem_flags.COPY_HOST_PTR,hostbuf=np.ascontiguousarray(a))
    def rank(self,data,size=64):
        t=time.perf_counter()
        q,P,D,w,sim=data
        tree=cKDTree(P[:,:2])
        rows=tree.query_ball_point(self.cells*64.+32.,206.)
        offsets=np.r_[0,np.cumsum(list(map(len,rows)))].astype('i4')
        links=np.concatenate(rows).astype('i4')
        lon=np.arctan2(D[:,1],D[:,0])
        sector=np.floor(16*lon/math.tau)
        strength=(np.clip(w*129,.2,2.1)*np.clip((sim-.85)*10.,.15,1.3)).astype('f')
        table=np.column_stack([P,D[:,2],lon,strength,q%32,sector]).astype('f')
        inputs=[self.copy(a)for a in (offsets,links,table)]
        ready=time.perf_counter()
        scores=np.empty(self.n,'f');az=np.empty(self.n,'f')
        for j in range(0,self.n,65536):
            n=min(self.n-j,65536)
            self.kernel(self.queue,(64*n,),(64,),self.pts,self.region,*inputs,self.values,self.headings,np.int32(j))
        cl.enqueue_copy(self.queue,scores,self.values);cl.enqueue_copy(self.queue,az,self.headings)
        if not np.isfinite(scores).all()or not np.isfinite(az).all()or abs(az).max()>math.tau:raise ValueError('Bad result')
        finished=time.perf_counter()
        ids=np.argpartition(scores,-8192)[-8192:]
        candidates=[]
        for i in ids[np.argsort(-scores[ids])]:
            u=self.xyz[i].tolist()
            if any(math.dist(h.eye,u)<5. and abs(angle(h.heading-az[i]))<.16 for h in candidates):continue
            candidates.append(Hit(int(i),u,angle(az[i]),float(scores[i])))
            if len(candidates)==size:break
        return candidates,dict(build=scale(ready-t),lookup=scale(finished-ready),total=scale(time.perf_counter()-t))
if __name__=='__main__':
    bank=GridVotes()
    for name in sys.argv[1:]or ['R02-10','R02-22','R03-10','R07-22','S002','S050','S057','S069','W07','W31','W32','W35','k04-fog']:
        hits,run=bank.rank(cached(name))
        print(name,run['total'],[(np.round(h.eye,1).tolist(),round(h.score))for h in hits[:3]],flush=True)
        write(CACHE/f'geometry-{name}.json',dict(hits=[asdict(h)for h in hits],seconds=run))
