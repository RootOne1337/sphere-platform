"""Find 3D correspondences by descriptor words from the existing 3.18M-landmark survey."""
from Field.finder import *
from Field.bundle import unit_rays
from scipy.spatial import cKDTree
ROOT=WORLD/'feature-v4'
WORD_CL=r"""
// One work group returns its strongest unique candidate from a dictionary posting block.
__kernel void roots(__global const uchar16 *vectors, __global const float16 *desc,
                    __global const int *post, __global const int *ends,
                    __global const int *features, __global int *winner,__global float *values){
    int i=get_local_id(0),j=get_group_id(0),r=post[j]+i,q=features[j];
    __local float score[64];__local int id[64];
    float sum=0.f;
    if(r<ends[j]){
        #pragma unroll
        for(int t=0;t<8;t++){
            float16 d=convert_float16(vectors[8*r+t])*desc[q*8+t];
            float4 a=d.s0123+d.s4567+d.s89ab+d.scdef;
            sum+=(a.x+a.y)+(a.z+a.w);
        }
    }
    score[i]=sum;id[i]=r;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=32;k>0;k>>=1){
        if(i<k && score[i+k]>score[i]){
            score[i]=score[i+k];id[i]=id[i+k];
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(i==0){winner[j]=id[0];values[j]=score[0]*(1.f/255.f);}
}
"""

def keypoints(sweep,two=True):
    points=[];vectors=[];ids=[]
    for w,h,f,num in ([(208,120,67.,145),(320,180,100.5,160)] if two else [(208,120,67.,170)]):
        engine=cv2.SIFT_create(nfeatures=num,contrastThreshold=.018)
        clahe=cv2.createCLAHE(clipLimit=2.,tileGridSize=(8,6))
        for i,(im,az) in enumerate(zip(sweep.images,sweep.angles)):
            small=cv2.resize(im,(w,h),interpolation=cv2.INTER_AREA)
            k,d=engine.detectAndCompute(clahe.apply(gray(small)),None)
            if d is None:continue
            u=np.array([p.pt for p in k])
            u=(u+.5)*[640/w,360/h]-.5
            points.append(unit_rays(u,az,sweep.pitch,F))
            vectors.append(np.sqrt(d/np.maximum(d.sum(1,keepdims=True),1.e-7)))
            ids.extend([i]*len(d))
    if not ids:raise ValueError('No local features')
    return np.concatenate(points),np.concatenate(vectors),np.asarray(ids)

class Words:
    def __init__(self,bank):
        t=time.perf_counter()
        if read(ROOT/'dictionary.json')['revision']!=REV:raise ValueError('Stale visual landmarks')
        self.ctx=bank.ctx;self.queue=bank.queue
        self.key=cl.Program(self.ctx,WORD_CL).build(cache_dir=str(CACHE)).roots
        self.centres=np.load(ROOT/'dictionary.npy')
        self.ends=np.load(ROOT/'offsets.npy').astype('i4')
        self.xyz=np.load(ROOT/'xyz.npy')
        raw=np.load(ROOT/'descriptors.npy',mmap_mode='r')
        assert len(raw)==len(self.xyz)==self.ends[-1] and raw.shape[1]==128 and len(self.ends)==len(self.centres)+1
        self.gpu=cl.Buffer(self.ctx,cl.mem_flags.READ_ONLY|cl.mem_flags.COPY_HOST_PTR,hostbuf=raw)
        self.seconds=scale(time.perf_counter()-t)

    def lookup(self,d,probes=4,retain=12):
        before=time.perf_counter()
        # Independent features may not spread the same texture to multiple locations in one 2 m cell.
        top=np.argpartition(-(d@self.centres.T),probes-1,axis=1)[:,:probes].ravel()
        index=np.arange(len(top),dtype='i4')//probes
        order=np.argsort(top)
        words=top[order];index=index[order]
        a=self.ends[words];b=self.ends[words+1]
        sizes=(b-a+63)//64
        ptr=np.repeat(a,sizes)+64*(np.arange(sizes.sum())-np.repeat(np.cumsum(sizes)-sizes,sizes))
        ends=np.repeat(b,sizes)
        point_ids=np.repeat(index,sizes).astype('i4')
        flags=cl.mem_flags
        inputs=[cl.Buffer(self.ctx,flags.READ_ONLY|flags.COPY_HOST_PTR,hostbuf=np.ascontiguousarray(v)) for v in (d,ptr.astype('i4'),ends,point_ids)]
        best=np.empty(len(ptr),'i4');values=np.empty(len(ptr),'f')
        out=[cl.Buffer(self.ctx,flags.WRITE_ONLY,best.nbytes)for _ in range(2)]
        self.key(self.queue,(len(ptr)*64,),(64,),self.gpu,*inputs,*out)
        cl.enqueue_copy(self.queue,best,out[0]);cl.enqueue_copy(self.queue,values,out[1])
        if not np.isfinite(values).all() or np.max(values)>1.12:raise RuntimeError('Invalid word scores')
        order=np.lexsort((-values,point_ids))
        sorted_id=point_ids[order];k=np.arange(len(order));new=np.r_[True,sorted_id[1:]!=sorted_id[:-1]]
        origin=np.maximum.accumulate(k*new)
        passed=(values[order]>.82)&(k-origin<retain)&(values[order]>values[order[origin]]-.068)
        ids=order[passed];q=point_ids[ids];r=best[ids];score=values[ids]
        loc=self.xyz[r]
        key=np.floor(loc/2.1).astype(int)
        idx=np.lexsort((-score,key[:,0],key[:,1],key[:,2],q))
        keys=np.c_[q,key][idx];sel=idx[np.r_[True,(np.diff(keys,axis=0)!=0).any(1)]]
        return q[sel],loc[sel],score[sel],time.perf_counter()-before

    def detect(self,sweep,mode=True):
        t=time.perf_counter()
        dirs,d,ids=keypoints(sweep,mode)
        q,pos,score,lookup=self.lookup(d)
        # Repeated textures have many alternatives. Downweight their influence on candidate regions.
        hi=np.full(len(d),-1.)
        np.maximum.at(hi,q,score)
        freq=np.bincount(q,weights=np.exp(64*(score-hi[q])),minlength=len(d))
        weight=np.exp(46*(score-hi[q]))*(score-.78)**2/np.sqrt(freq[q])
        return (q,pos.astype(float),dirs[q],weight,score),dict(features=len(d),pairs=len(q),lookup=scale(lookup),
                                                               total=scale(time.perf_counter()-t))

def regions(pos,w):
    out=[]
    for size in (48.,108.):
        for shift in (0.,.5):
            grid=np.floor(pos[:,:2]/size+shift)
            ids=(grid[:,1]*4096+grid[:,0]).astype(int)
            key,first,inv=np.unique(ids,return_index=True,return_inverse=True)
            mass=np.bincount(inv,weights=w)
            for i in np.argsort(-mass)[:60]:
                c=(grid[first[i]]+.5-shift)*size
                out.append((mass[i]*(48/size)**.79,c))
    centers=[]
    for m,c in sorted(out,key=lambda item:-item[0]):
        if any(np.linalg.norm(c-t)<48 for t in centers):continue
        centers.append(c)
        if len(centers)>=35:break
    return centers

def pair_candidates(P,D,weights,seed=8223,cap=18000):
    """Two gravity-oriented rays give up to two camera centres, with unknown absolute yaw."""
    n=len(P)
    if n<6:return np.empty((0,4))
    if n*(n-1)//2>cap:
        rng=np.random.default_rng(seed)
        i,j=rng.choice(n,size=(2,cap),p=weights/weights.sum())
    else:i,j=np.triu_indices(n,1)
    hor=np.linalg.norm(D[:,:2],axis=1)
    u=D[:,:2]/hor[:,None];tan=D[:,2]/hor
    delta=P[i]-P[j]
    h=delta[:,2]
    base=np.linalg.norm(delta[:,:2],axis=1)
    c=np.einsum('ij,ij->i',u[i],u[j])
    s=tan[i]**2+tan[j]**2
    valid=(base>2.3)&(abs(c)<.994)&(s>.002)
    i,j,h,base,c,s=[a[valid]for a in (i,j,h,base,c,s)]
    # z_i - z_j = tan(e_i) r_i - tan(e_j) r_j. Intersect this line with the planimetric constraint.
    a=tan[i]*h/s;b=-tan[j]*h/s
    f=tan[j]/np.sqrt(s);g=tan[i]/np.sqrt(s)
    A=f*f+g*g-2*c*f*g
    B=a*f+b*g-c*(f*b+a*g)
    C=a*a+b*b-2*c*a*b-base*base
    disc=B*B-A*C
    rows=[]
    for sign in (-1,1):
        t=(-B+sign*np.sqrt(np.maximum(0,disc)))/A
        ri=a+t*f;rj=b+t*g
        ok=(disc>0)&(ri>1.3)&(rj>1.3)&(ri<128)&(rj<128)
        if not ok.any():continue
        v=ri[ok,None]*u[i[ok]]-rj[ok,None]*u[j[ok]]
        gap=P[i[ok],:2]-P[j[ok],:2]
        yaw=np.arctan2(gap[:,1],gap[:,0])-np.arctan2(v[:,1],v[:,0])
        x,y=u[i[ok]].T;co=np.cos(yaw);si=np.sin(yaw)
        rays=np.c_[x*co-y*si,x*si+y*co,tan[i[ok]]]
        center=P[i[ok]]-ri[ok,None]*rays
        height=(center[:,2]>np.min(P[:,2])-17)&(center[:,2]<np.median(P[:,2])+5)
        rows.append(np.c_[center,np.arctan2(si,co)][height])
    return np.concatenate(rows)if rows else np.empty((0,4))
