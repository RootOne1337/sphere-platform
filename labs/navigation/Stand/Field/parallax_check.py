"""Independent CPU score for randomly selected yaw and translation hypotheses."""
from Field.parallax import *

def compute(xyz,ref,weight,pose,yaw,sensed):
    v=xyz[:,:3].astype(float)-pose[:3]
    radius=np.linalg.norm(v[:,:2],axis=1)
    u=1+((np.arctan2(v[:,1],v[:,0])-yaw-pose[3])/SPAN)%AZ
    v=TOP-np.arctan2(v[:,2],radius)/SPAN
    a=u.astype(int);b=np.floor(v).astype(int).clip(0,ROWS-2)
    tx=(u-a)[:,None];ty=(v-b)[:,None]
    p=(sensed[b,a]*(1-tx)+sensed[b,a+1]*tx)*(1-ty)+(sensed[b+1,a]*(1-tx)+sensed[b+1,a+1]*tx)*ty
    use=(v>=1.)&(v<ROWS-1)&(radius>=.65)&(p[:,0]>=0.)
    w=weight[:,None]*use[:,None]
    if w.sum()<38:return np.full(4,-1.)
    def center(x):return x-(w*x).sum(0)/w.sum()
    x=center(ref.astype(float));y=center(p)
    def norm(x):return (x*x*w).sum(0)+[.57,8.,.48,.48]
    return (x*y*w).sum(0)/np.sqrt(norm(x)*norm(y))

def check():
    rng=np.random.default_rng(1085491);stats_=[]
    def observer(pts,ref,w,ids,p,h,step,obs,result):
        errors=[]
        for _ in range(120):
            i=rng.integers(len(p));j=rng.integers(len(step))
            k=ids[i]
            exact=compute(pts[k],ref[k],w[k],p[i]+step[j],h[i],obs)
            errors.append(float(np.abs(exact-result[i,j]).max()))
            if errors[-1]>.002:
                print('delta',len(stats_),i,j,k,p[i]+step[j],h[i],exact,result[i,j],flush=True)
        stats_.extend(errors)
    solver=Reproject(*[np.load(WORLD/f'world-{s}.npy',mmap_mode='r')for s in ('rgb565','depth-cm')])
    for key,batch in packets(RUNS/'unseen',{'U002','U011','U026','U053'}):
        proposals=pool(np.load(CACHE/f'color-unseen-{key}.npz'),20)
        solver.solve(proposals,calibrate(batch,'unseen'),observer=observer)
    r=dict(device=solver.ctx.devices[0].name,rows=len(stats_),channels=4,absError=stats(stats_),version=VERSION,
           worst=max(stats_),above002=sum(x>.002 for x in stats_))
    print(r,flush=True)
    if len(stats_)!=1440 or r['worst']>.005:raise ValueError('Parallax checks failed')
    save('parallax-check',r)
if __name__=='__main__':check()
