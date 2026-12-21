"""Concurrent reads from the existing mapped atlas. No copy of the atlas is kept in application RAM."""
from Field.terrain import ExteriorMap,Terrain
from Field import *
from concurrent.futures import ThreadPoolExecutor

class Streaming(ExteriorMap):
    def fetch(self,used):
        if len(used)<800:return super().fetch(used)
        if used[0]<0 or used[-1]>=len(self.eyes)or np.any(np.diff(used)<=0):raise ValueError('Unsorted station ids')
        # Interleave colour and depth reads for independent windows of the sparse, sorted set.
        k=np.searchsorted(used,self.original)
        c=np.empty((len(used),12,72),'<u2');d=np.empty_like(c)
        def fill(src,out,l,r):
            out[l:r]=src[used[l:r]]
        with ThreadPoolExecutor(max_workers=8)as io:
            futures=[io.submit(fill,src,out,l,min(l+1024,k))for l in range(0,k,1024)
                     for src,out in ((self.color,c),(self.depth,d))]
            if k<len(used):
                from Field.outfield import decode
                c[k:],d[k:]=decode(self.buffer[used[k:]-self.original])
            for task in futures:task.result()
        return c,d

class Live(Terrain):
    profile=Streaming
    @staticmethod
    def verified(trial):
        q=trial['checks'][-1]
        return bool(q and q['accepted']and q['ratio']>=.86 and q['residual']<=.40)
