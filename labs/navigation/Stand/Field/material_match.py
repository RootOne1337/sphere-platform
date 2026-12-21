"""Recognize combinations of texture details. Repeated materials on the map have little voting weight.
Search only proposes local geometry. Positions are never authorized by a material ID.
"""
from Field.surfaces import *
from Field.word_probe import example
from Field.bundle import unit_rays
from Field.anchors import features,gray
from Field.partials import candidates
from collections import Counter
import pyopencl as cl
import cv2

KERNEL=r"""
__kernel void words(__global const uchar16 *a,__global const float16 *b, __global const float *norm,
                   __global float *values,__global int *indices,int count,int queries,int start){
    int row=get_global_id(0),j=get_local_id(0);
    int q=get_group_id(1)*8;
    __local float16 obs[64];
    if(j<64)obs[j]=b[q*8+j];
    barrier(CLK_LOCAL_MEM_FENCE);
    float8 score=(float8)0.f;
    for(int f=0;f<8;f++){
        float16 train=convert_float16(a[(start+row)*8+f]);
        #pragma unroll
        for(int k=0;k<8;k++){
            float16 prod=train*obs[k*8+f];
            float4 parts=prod.s0123+prod.s4567+prod.s89ab+prod.scdef;
            score[k]+=(parts.x+parts.y)+(parts.z+parts.w);
        }
    }
    __local float8 top[128];__local int8 ix[128];
    top[j]=score*norm[row+start];
    ix[j]=(int8)(row+start);
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int span=64;span;span>>=1){
        if(j<span){
            int8 win=top[j]<top[j+span];
            top[j]=select(top[j],top[j+span],win);
            ix[j]=select(ix[j],ix[j+span],win);
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(j<8){
        int u=(q+j)*count+get_group_id(0);
        values[u]=top[0][j];indices[u]=ix[0][j];
    }
}
"""

class SurfaceSearch:
    def __init__(self):
        started=time.perf_counter()
        self.index=read(LINKS)
        if self.index['source']!=source()or self.index['sha256']!=digest(CODES):raise ValueError('Stale material codebook')
        a=np.load(CODES)
        self.material=a['material']
        self.uv=a['uv']
        dev=max((d for p in cl.get_platforms() for d in p.get_devices(cl.device_type.GPU)),
            key=lambda d:(not d.host_unified_memory,d.max_compute_units*d.max_clock_frequency))
        self.ctx=cl.Context([dev]);self.queue=cl.CommandQueue(self.ctx)
        self.kernel=cl.Program(self.ctx,KERNEL).build(cache_dir=str(CACHE)).words
        data=a['vector'];self.n=len(data)
        pad=(-len(data))%128
        data=np.pad(data,((0,pad),(0,0)))
        self.total=len(data)
        norms=1/np.sqrt(np.einsum('ij,ij->i',data,data,dtype='f').clip(1))
        self.bank=self.copy(data);self.norms=self.copy(norms)
        with closing(scene_db())as con:
            self.counts=dict(con.execute('select model,count(*)from instance group by model').fetchall())
        print('material index',self.n,scale(time.perf_counter()-started),flush=True)
    def copy(self,a):
        return cl.Buffer(self.ctx,cl.mem_flags.READ_ONLY|cl.mem_flags.COPY_HOST_PTR,hostbuf=np.ascontiguousarray(a))
    def match(self,desc,k=8):
        if desc.dtype!=np.float32 or desc.shape[1]!=128:raise ValueError('Invalid feature array')
        n=len(desc);desc=np.pad(desc,((0,(-n)%8),(0,0)))
        query=self.copy(desc);m=len(desc)
        batch=32768
        scores=np.empty((m,batch//128),'f');idx=np.empty_like(scores,dtype='i4')
        hs=cl.Buffer(self.ctx,cl.mem_flags.WRITE_ONLY,scores.nbytes)
        hi=cl.Buffer(self.ctx,cl.mem_flags.WRITE_ONLY,idx.nbytes)
        values=np.zeros((n,k),'f');ids=np.zeros((n,k),'i4')
        for u in range(0,self.total,batch):
            size=min(batch,self.total-u);num=size//128
            self.kernel(self.queue,(size,m//8),(128,1),self.bank,query,self.norms,hs,hi,np.int32(num),np.int32(n),np.int32(u))
            cl.enqueue_copy(self.queue,scores.ravel()[:m*num],hs)
            cl.enqueue_copy(self.queue,idx.ravel()[:m*num],hi)
            z=np.hstack([values,scores.ravel()[:n*num].reshape(n,num)])
            l=np.hstack([ids,idx.ravel()[:n*num].reshape(n,num)])
            pick=np.argpartition(z,-k,axis=1)[:,-k:]
            values=np.take_along_axis(z,pick,axis=1);ids=np.take_along_axis(l,pick,axis=1)
        order=np.argsort(-values,axis=1)
        values=np.take_along_axis(values,order,axis=1);ids=np.take_along_axis(ids,order,axis=1)
        if not np.isfinite(values).all()or values.max()>1.0001 or ids.min()<0 or ids.max()>=self.n:raise ValueError('Invalid material match')
        return ids,values

def query(sweep):
    dr=[];features_=[]
    for im,az in zip(sweep.images,sweep.angles):
        xy,d=features(gray(im))
        if d is None:continue
        dr.append(unit_rays(xy,az,sweep.pitch,201.))
        features_.append(d)
    if not dr:raise ValueError('No material query')
    rays=np.vstack(dr)
    # Keep one feature per angular cell across overlapping views.
    k=np.rint(rays*85).astype('i4')
    ids=np.unique(k,axis=0,return_index=True)[1]
    if len(ids)>2200:ids=ids[np.linspace(0,len(ids)-1,2200).astype(int)]
    return rays[ids],np.vstack(features_)[ids]

def rank(bank,rays,idx,values):
    material=bank.material[idx]
    margin=values[:,0]-values[:,1];peak=values[:,0]
    scores=Counter();quantity=Counter();data={}
    for i in range(len(rays)):
        best=idx[i,0];mat=int(material[i,0])
        base=float(peak[i])
        if base<.825:continue
        ref=bank.index['models'][mat]
        n=sum(bank.counts.get(mid,0)for mid in ref)
        if not n:continue
        inc=(max(.0,float(margin[i]))+.012)**1.35*max(.001,base-.82)**1.7*10000/math.sqrt(n)
        scores[mat]+=inc;quantity[mat]+=1
        data.setdefault(mat,[]).append((i,int(best),scale(base),scale(margin[i])))
    mass=Counter();contrib={}
    for mat,v in scores.items():
        for mid in bank.index['models'][mat]:
            if mid not in bank.counts:continue
            mass[mid]+=math.sqrt(v)
            contrib.setdefault(mid,[]).append([mat,scale(v),quantity[mat]])
    leaders=[]
    for mid,v in mass.most_common(90):
        parts=sorted(contrib[mid],key=lambda t:-t[1])
        leaders.append(dict(model=mid,frequency=bank.counts[mid],value=scale(v),materials=parts))
    return dict(models=leaders,textures=[[k,scale(v),quantity[k],bank.index['models'][k][:10]]for k,v in scores.most_common(40)])

def study(bank,name,sweep):
    t=time.perf_counter()
    rays,desc=query(sweep)
    start=time.perf_counter()
    ids,scores=bank.match(desc)
    end=time.perf_counter()
    result=rank(bank,rays,ids,scores)
    result.update(seconds=scale(end-start),total=scale(time.perf_counter()-t),queries=len(rays),name=name)
    write(CACHE/f'materials-{name}.json',result)
    np.savez_compressed(CACHE/f'materials-{name}.npz',rays=rays,ids=ids,values=scores)
    print(name,result['total'],result['seconds'],[(h['model'],h['frequency'],h['value'])for h in result['models'][:6]],flush=True)
    return result
if __name__=='__main__':
    bank=SurfaceSearch()
    for name in sys.argv[1:]or ['R02-10','R02-22','R03-10','S002','S050','S057','W32']:
        study(bank,name,example(name))
    if not sys.argv[1:]:
        for name,sweep in candidates():study(bank,name,sweep)
