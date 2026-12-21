"""Independent floor witness from textured triangles at 30 Hz, including both sides of the feet."""
from Field.gait import *
def verify(name):
    trace=np.load(RUNS/(name+'.npz'))['pose']
    xyz=trace[:,1:4].copy()
    f,r=directions(trace[:,4])
    points=np.stack([xyz,xyz+np.c_[r*.105,np.zeros(len(r))],xyz-np.c_[r*.105,np.zeros(len(r))]],axis=1)
    tiles=np.floor(xyz[:,:2]/192).astype(int)
    heights=np.full(points.shape[:2],np.nan)
    for i,j in np.unique(tiles,axis=0):
        indices=np.flatnonzero((tiles[:,0]==i)&(tiles[:,1]==j));x=i*192;y=j*192
        scene=sc.Scene((x,x+192,y,y+192),REV,texture_limit=96)
        z,valid=ground(scene,points[indices].reshape(-1,3))
        heights[indices]=np.where(valid,z,np.nan).reshape(-1,3)
        del scene
    missing=(~np.isfinite(heights)).any(1)
    delta=abs(np.diff(heights[:,0],prepend=heights[0,0]))
    gaps=missing|(delta>.34)
    ds=np.diff(trace[:,7],prepend=0.)
    r=dict(frames=len(trace),rays=heights.size,missingRays=int(np.isnan(heights).sum()),gapLength=scale(ds[gaps].sum()),
           highSteps=int((delta>.34).sum()),heightJump=stats(delta[np.isfinite(delta)]),
           offset=stats((heights[:,0]-xyz[:,2])[~missing]),examples=np.flatnonzero(gaps)[:10].tolist())
    print(name,len(trace),r['missingRays'],r['gapLength'],r['highSteps'],r['heightJump']['max'],flush=True)
    write(RUNS/(name+'-support.json'),dict(**r,trace=digest(RUNS/(name+'.npz'))))
    return r
if __name__=='__main__':
    for name in sys.argv[1:]:verify(name)
