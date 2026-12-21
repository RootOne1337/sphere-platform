"""Independent finite-polyline distance audit over a complete trajectory, with vertex normals."""
from Field.scooter import *
from scipy.spatial import cKDTree

class Axis:
    def __init__(self,ref):
        self.p=np.array(ref.p)[:,:2]
        self.s=np.array(ref.s)
        ds=np.diff(self.s)
        self.unit=np.diff(self.p,axis=0)/ds[:,None]
        self.normal=self.unit[:,::-1]*[1,-1]
        join=self.normal[:-1]+self.normal[1:]
        self.vertex=np.vstack((self.normal[0],join/np.linalg.norm(join,axis=1)[:,None],self.normal[-1]))
        self.ds=ds

    def audit(self,places):
        # Orthogonal projection is clipped to the actual edge; a bend is not two infinite roads.
        p=self.p[:-1]
        d=places[:,None,:]-p
        t=np.clip(np.einsum('ijk,jk->ij',d,self.unit),0,self.ds)
        residual=d-self.unit*t[:,:,None]
        err2=np.einsum('ijk,ijk->ij',residual,residual)
        j=err2.argmin(1);idx=np.arange(len(t));r=residual[idx,j];u=t[idx,j]
        normals=np.where((u<.00001)[:,None],self.vertex[j],self.normal[j])
        normals=np.where((u>self.ds[j]-.00001)[:,None],self.vertex[j+1],normals)
        side=np.sign((r*normals).sum(1))*np.sqrt(err2[idx,j])
        return side,self.s[j]+u

def score(ref,a,*,projector=None):
    axis=Axis(ref)
    right=np.column_stack((np.sin(a[:,4]),-np.cos(a[:,4])))
    forward=np.column_stack((np.cos(a[:,4]),np.sin(a[:,4])))
    half_length=BIKE['size'][1]/2
    poses=[a[:,1:3]]
    for x in (-HALF,HALF):
        for y in (-half_length,0,half_length):
            poses.append(poses[0]+x*right+y*forward)
    all_points=np.vstack(poses)
    rows=[projector(axis,all_points)] if projector else [axis.audit(all_points[j:j+640]) for j in range(0,len(all_points),640)]
    lateral=np.hstack([r[0]for r in rows]).reshape(len(poses),-1)
    along=np.hstack([r[1]for r in rows])[:len(a)]
    ds=np.diff(a[:,7],prepend=0.)
    touch=lateral.min(0)
    corners=[];junction=np.zeros(len(a),bool)
    for j in range(1,len(ref.p)-1):
        turn=math.degrees(angle(longitude(ref.p[j],ref.p[j+1])-longitude(ref.p[j-1],ref.p[j])))
        if abs(turn)<30:continue
        region=abs(along-ref.s[j])<9
        if not region.any():continue
        junction|=region
        part=a[region]
        change=np.diff(np.unwrap(part[:,4])).sum()
        stable=(part[:,5]>.7)&(abs(part[:,6])>.15)
        corners.append(dict(m=scale(ref.s[j]),deg=scale(turn),net=scale(math.degrees(change)),
                     headingOK=bool(turn*change>0),speed=scale(np.mean(part[:,5])),time=scale(part[0,0]),
                     clearance=scale(min(touch[region])),steerCorrect=scale(np.mean(turn*part[stable,10]>0)) if stable.any()else None))
    return dict(frames=len(a),observedTurns=corners,probePoints=len(poses)*len(a),
                axis=stats(lateral[0]),body=stats(touch),negative=scale(ds[lateral[0]<=0].sum()),
                bodyOverlap=scale(ds[touch<=0].sum()),outsideJunction=scale(ds[(touch<=0)&~junction].sum()),
                span=scale(ds[junction].sum()),unexpectedDirection=[v['m']for v in corners if not v['headingOK']])

def check(name):
    summary=read(RUNS/(name+'.json'));f=RUNS/(name+'.npz')
    if digest(f)!=summary['trace']['sha256']:raise ValueError('invalid trace')
    a=np.load(f)['pose'];result=score(Arc(summary['road']),a)
    print(name,summary['result'],len(result['observedTurns']),result['body']['min'],result['negative'],result['bodyOverlap'],result['unexpectedDirection'],flush=True)
    write(RUNS/(name+'-axis.json'),dict(**result,trace=summary['trace']))
    return result
if __name__=='__main__':
    for name in sys.argv[1:]or ['adapt-'+str(i)for i in [0,1,3,4,5,6]]:
        check(name)
