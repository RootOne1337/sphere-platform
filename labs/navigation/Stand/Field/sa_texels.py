"""Fused CPU shading for observing the existing offline scene. No change to map or renderer assets."""
from Field.ray_bank import sc
from Field import *
from numba import njit

@njit(cache=True,nogil=True)
def shade(idx,origins,rays,offset,tri,tfar,hit_u,hit_v,uv,material,sizes,at,texels,light,color,depth,again,positions,cutoff):
    m=0
    for j in range(len(idx)):
        k=idx[j]
        cell=tri[j]
        d=tfar[j]+offset[k]
        if cell<0 or d<=.015 or d>cutoff:continue
        if cell>=len(material):raise ValueError('Bad triangle')
        mat=material[cell]
        u=hit_u[j];v=hit_v[j]
        x=uv[cell,0,0]+u*(uv[cell,1,0]-uv[cell,0,0])+v*(uv[cell,2,0]-uv[cell,0,0])
        y=uv[cell,0,1]+u*(uv[cell,1,1]-uv[cell,0,1])+v*(uv[cell,2,1]-uv[cell,0,1])
        i=int((x-np.floor(x))*sizes[mat,0]);l=int((y-np.floor(y))*sizes[mat,1])
        ptr=at[mat]+l*sizes[mat,0]+i
        if ptr<0 or ptr>=len(texels):raise ValueError('Bad texel')
        if texels[ptr,3]>=125:
            depth[k]=d
            for z in range(3):
                color[k,z]=np.float32(texels[ptr,z]*light[cell])
        else:
            offset[k]=d+np.float32(.025)
            again[m]=k
            for z in range(3):positions[m,z]=origins[k,z]+rays[k,z]*offset[k]
            m+=1
    return m

class Quick(sc.Scene):
    def sample(self,origins,rays,*,weather='day'):
        if weather!='day':return super().sample(origins,rays,weather=weather)
        origins,rays=(np.ascontiguousarray(x,'f')for x in (origins,rays))
        n=len(rays)
        if rays.shape!=(n,3)or origins.shape!=(n,3):raise ValueError('Ray shape')
        color=np.broadcast_to(sc.SKY,(n,3)).copy();depth=np.zeros(n,'f')
        idx=np.arange(n,dtype='i4')
        offset=np.zeros(n,'f')
        positions=np.empty_like(origins)
        again=np.empty_like(idx)
        active=origins
        for turn in range(6):
            if not len(idx):break
            hit=self.scene.run(active,rays[idx]if turn else rays,output=1)
            m=shade(idx,origins,rays,offset,hit['primID'],hit['tfar'],hit['u'],hit['v'],self.uv,self.material,
                    self.sizes,self.offsets,self.texels,self.light,color,depth,again,positions,sc.RANGE)
            if not m:break
            idx=again[:m]
            active=positions[:m]
        return np.uint8(np.clip(color+.5,0,255)),depth

def test():
    from Field.sa_session import NATIVE
    from Field.context import directions
    rows=[]
    for name in ['delivery-f','mix-j','journey-f']:
        p=read(NATIVE/f'{name}.json')
        starts=np.asarray(p['skeleton'])[::125,13:16]
        start=starts[min(1,len(starts)-1)].astype('f')
        x,y,z=start
        scene=Quick((x-30,x+30,y-30,y+30),REV,texture_limit=256)
        ray=directions(np.arange(896)*math.tau/896,np.linspace(.40,-.98,220)).reshape(-1,3)
        origin=np.broadcast_to(start,ray.shape)
        tick=time.perf_counter();a,b=sc.Scene.sample(scene,origin,ray);t0=time.perf_counter()-tick
        scene.sample(origin,ray)
        tick=time.perf_counter();c,d=scene.sample(origin,ray);t1=time.perf_counter()-tick
        mismatch=int((a!=c).any(1).sum())
        delta=int(np.abs(a.astype('i4')-c).max())
        print(name,len(ray),mismatch,delta,float(np.abs(b-d).max()),scale(t0),scale(t1),flush=True)
        if mismatch or not np.array_equal(b,d):raise AssertionError('Reference mismatch')
        rows.append(dict(input=name,rays=len(ray),mismatch=mismatch,maxDelta=delta,
                         reference=scale(t0),fused=scale(t1)))
    save('sa-texels-a',dict(rows=rows,code=digest(Path(__file__)),scope='Day map reference. Single warm run per case. RGB and depth equality on three test bearings.'))
if __name__=='__main__':test()
