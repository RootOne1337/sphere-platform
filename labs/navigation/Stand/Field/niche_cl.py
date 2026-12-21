"""Faster comparison of views inside tunnels and closed courtyards, derived from the horizon map."""
from Field.indoor import *
from Field.rings import cl

class Roof:
    def __init__(self,bank):
        t=time.perf_counter()
        self.ctx=bank.ctx;self.queue=bank.queue;self.kernel=bank.kernel
        scene=Niche();n=self.n=len(scene.eyes)
        self.eyes=scene.eyes;self.ids=scene.ids
        flags=cl.mem_flags
        self.out=cl.Buffer(self.ctx,flags.WRITE_ONLY,n*4);self.i=cl.Buffer(self.ctx,flags.WRITE_ONLY,n)
        self.query=cl.Buffer(self.ctx,flags.READ_ONLY,192*16*4)
        self.coef={};self.model={}
        piece=960
        for start in range(0,n,piece):
            block=slice(start,start+piece)
            for k,x in spherical(*scene.decode(block),small=True):
                if k not in self.model:
                    self.model[k]=cl.Buffer(self.ctx,flags.READ_ONLY,n*192*16)
                    self.coef[k]=np.zeros(n,dtype='f')
                q=np.ascontiguousarray(np.rint(x.transpose(0,2,1)*46.),dtype='i1')
                self.coef[k][block]=1/np.sqrt((q.astype('f')**2).sum((1,2))+80.*46**2)
                cl.enqueue_copy(self.queue,self.model[k],q,dst_offset=start*192*16)
        self.bytes=len(self.model)*n*192*16
        self.init=scale(time.perf_counter()-t)
        print('roof map',self.init,self.bytes,flush=True)
    def evaluate(self,sweep,n=160):
        ims=[cv2.GaussianBlur(im,(0,0),2.65)for im in sweep.images]
        rgb,visible=polar(ims,sweep.angles,sweep.pitch,192,BANDS)
        y=rgb@np.array([.30,.55,.15],dtype='f')
        out={}
        score=np.empty(self.n,dtype='f');heading=np.empty(self.n,'u1')
        for k,r in spherical(y[None],visible[None],small=True):
            v=r[0]
            q=np.ascontiguousarray(v.T/np.sqrt(np.sum(v*v)+80.),'f')
            cl.enqueue_copy(self.queue,self.query,q)
            self.kernel(self.queue,(self.n*192,),(192,),self.model[k],self.query,self.out,self.i,np.int32(0))
            cl.enqueue_copy(self.queue,score,self.out);cl.enqueue_copy(self.queue,heading,self.i)
            score*=self.coef[k]
            if not np.isfinite(score).all()or abs(score).max()>1.001 or heading.max()>=192:raise ValueError('Closed map invalid')
            idx=np.argpartition(-score,n)[:n];sel=idx[np.argsort(-score[idx])]
            out[k]=np.c_[self.eyes[sel],heading[sel]*math.tau/192,score[sel],self.ids[sel]].astype('f')
        return out
