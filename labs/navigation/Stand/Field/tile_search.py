"""Fast local verification of all possible ground phases without loading every district."""
from Field.above import *
from Field.ray_bank import LOBES,BANDS,GRID,PACK,STRIDE
from scipy.spatial import cKDTree

class GroundSearch:
    def __init__(self):
        self.eyes=np.load(GRID)['eyes']
        self.tree=cKDTree(self.eyes)
        self.atlas=np.memmap(PACK,mode='r',dtype='u1',shape=(len(self.eyes),STRIDE))
    def score(self,layout,sweep):
        poses=np.concatenate(fold(layout))
        dist,where=self.tree.query(poses[:,:3],k=5)
        ids,back=np.unique(where.ravel(),return_inverse=True)
        a=self.atlas[ids].reshape(-1,LOBES,8)
        intensities=np.stack([a&15,a>>4],axis=3).reshape(-1,LOBES,16).transpose(0,2,1)[:,:9].astype('f')
        mask=intensities<15
        rgb,visible=polar(sweep.images,sweep.angles,sweep.pitch,LOBES,BANDS[:9])
        y=rgb@np.array([.3,.55,.15],dtype='f')
        def whiten(arr,valid,sigma):
            def mean(v):return (v*valid).sum(2,keepdims=True)/(valid.sum(2,keepdims=True)+.001)
            z=(arr-mean(arr))*valid
            return np.clip(z/np.sqrt(mean(z*z)+sigma**2),-2.5,2.5).astype('f')
        known=whiten(intensities,mask,1.3)
        seen=whiten(y[None],visible[None],5.)[0]
        yaw=np.rint(poses[:,3]*LOBES/math.tau).astype(int)
        # Compare each local yaw to neighbouring reference bearings. Discard downward rays.
        result=[]
        for start in range(0,len(ids),512):
            a=known[start:start+512];m=mask[start:start+512]
            c=np.fft.irfft(np.sum(np.fft.rfft(a,axis=2)*np.fft.rfft(seen,axis=1).conj(),axis=1),n=LOBES)
            q=np.fft.irfft(np.sum(np.fft.rfft(m.astype('f'),axis=2)*np.fft.rfft(seen**2,axis=1).conj(),axis=1),n=LOBES)
            result.append(c/np.sqrt((q.clip(0)+50)*((a*a).sum((1,2))[:,None]+50)))
        values=np.concatenate(result)
        cand=values[back.reshape(where.shape)[:,:,None],(yaw[:,None,None]+np.arange(-2,3))%LOBES].max(2)
        w=1/(1+dist)
        scores=(cand*w).sum(1)/w.sum(1)
        return [Hit(-1,poses[i,:3].tolist(),poses[i,3].item(),float(scores[i]))for i in np.argsort(-scores)]

def search_test(engine,name='R02-10',mat=3324):
    p=read(CACHE/f'ground-{name}-{mat}.json')
    sweep=example(name)
    t=time.perf_counter()
    hits=engine.score(p['layout'],sweep)
    print(name,scale(time.perf_counter()-t),len(hits),[(np.round(h.eye,1).tolist(),scale(h.score))for h in hits[:3]],flush=True)
    ref=read(RUNS/'floor-R02-10.json')['checks'][0]['test']['eye']
    print('first near',next((i for i,h in enumerate(hits)if math.dist(h.eye,ref)<1.),None),flush=True)
if __name__=='__main__':
    engine=GroundSearch()
    for name in ['R02-10','R02-22']:search_test(engine,name)
