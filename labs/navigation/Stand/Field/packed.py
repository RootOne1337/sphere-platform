"""Disposable, bounded, checksummed 4-bit circular descriptor cache; no input frames stored."""
from Field.rings import *
import hashlib

PACK=r"""
__kernel void pack(__global const char2 *src,__global uchar *dst, int start) {
    int j=get_global_id(0);
    int2 pair=convert_int2_rte(convert_float2(src[j+start])*(7.f/125.f)) + (int2)7;
    dst[j]=pair.x+16*pair.y;
}
__kernel void unpack(__global const uchar *src,__global char2 *dst,int start) {
    int j=get_global_id(0),d=src[j];
    dst[j+start]=convert_char2_rte((float2)((d&15)-7,(d>>4)-7)*(125.f/7.f));
}
"""
def stamp():
    paths=[WORLD/f for f in ('positions.npz','world-rgb565.npy','world-depth-cm.npy')]
    return dict(revision=REV,sources={p.name:[p.stat().st_size,p.stat().st_mtime_ns] for p in paths},
             version=hashlib.sha256((CL.split('__kernel void search')[0]+PACK).encode()).hexdigest())

class Packed(Bank):
    def populate(self,encode,n,mode):
        if mode:raise ValueError('Packed index always searches the full map')
        path=CACHE/'profiles.q4';meta=CACHE/'profiles.json'
        if path.is_symlink()or meta.is_symlink():raise ValueError('unsafe cache')
        self.packed_bytes=self.bytes//2
        program=cl.Program(self.ctx,PACK).build(cache_dir=str(CACHE))
        chunk=2**25
        scratch=cl.Buffer(self.ctx,cl.mem_flags.READ_WRITE,chunk)
        buf=np.empty(chunk,'u1')
        check=hashlib.blake2b(digest_size=16)
        current=stamp()
        if path.exists() and meta.exists() and (cached:=read(meta)).get('stamp')==current and path.stat().st_size==self.packed_bytes:
            kernel=program.unpack
            with path.open('rb') as f:
                for start in range(0,self.packed_bytes,chunk):
                    m=min(self.packed_bytes-start,chunk)
                    if f.readinto(buf[:m])!=m:raise IOError('Truncated Q4 cache')
                    check.update(buf[:m])
                    cl.enqueue_copy(self.queue,scratch,buf[:m])
                    kernel(self.queue,(m,),None,scratch,self.gpu,np.int32(start))
            if check.hexdigest()==cached['hash']:
                self.cached=True;return
            print('Invalid cache. Rebuild from source.',flush=True)
        self.cached=False
        if shutil.disk_usage(HOME).free<17*2**30:raise RuntimeError('No space for descriptor cache')
        super().populate(encode,n,mode)
        check=hashlib.blake2b(digest_size=16)
        temp=path.with_suffix('.partial')
        if temp.is_symlink():raise RuntimeError('unsafe temporary path')
        pack=program.pack;unpack=program.unpack
        with temp.open('wb') as f:
            for start in range(0,self.packed_bytes,chunk):
                m=min(self.packed_bytes-start,chunk)
                pack(self.queue,(m,),None,self.gpu,scratch,np.int32(start))
                cl.enqueue_copy(self.queue,buf[:m],scratch)
                unpack(self.queue,(m,),None,scratch,self.gpu,np.int32(start))
                check.update(buf[:m]);f.write(buf[:m])
            f.flush()
        self.queue.finish()
        if stamp()!=current:raise RuntimeError('Source changed during build')
        temp.replace(path)
        write(meta,dict(stamp=current,hash=check.hexdigest(),bytes=self.packed_bytes))
if __name__=='__main__':
    b=Packed()
    print('cache hit',b.cached,b.packed_bytes,flush=True)
    from Field.blind import locate_queries,analyse
    for name in ['.','blind-v2','holdout-v3']:
        root=WORLD/name
        f=locate_queries(root,engine=lambda m:b,tag='q4-'+('classic' if name=='.' else name))
        analyse(root,f)
