"""Arc length geometry for controllers that only see their local path and estimated pose."""
from Field import *
import bisect
from dataclasses import dataclass

def dedup(seq,minimum=1.e-4):
    result=[]
    for p in seq:
        v=list(map(float,p))
        if not result or xy(v,result[-1])>minimum:result.append(v)
    return result

def cumulative(points):
    s=[0.]
    for p,q in zip(points,points[1:]):s.append(s[-1]+xy(p,q))
    return s

def mix(x,y,r):
    return [a+(b-a)*r for a,b in zip(x,y)]

class Arc:
    def __init__(self,path):
        self.p=dedup(path)
        if len(self.p)<2 or not np.isfinite(self.p).all():raise ValueError('Invalid way')
        self.s=cumulative(self.p)
        self.total=self.s[-1]
    def segment(self,d):
        return min(len(self.s)-2,max(0,bisect.bisect_right(self.s,d)-1))
    def at(self,d):
        i=self.segment(d)
        return mix(self.p[i],self.p[i+1],limit((d-self.s[i])/(self.s[i+1]-self.s[i]),0,1))
    def heading(self,s,width=1.):
        return longitude(self.at(max(0,s-width/2)),self.at(min(self.total,s+width/2)))
    def samples(self,step):
        return [self.at(s) for s in np.linspace(0,self.total,1+math.ceil(self.total/step))]
    def project(self,p,near=0.,back=2.,ahead=3.):
        lo=max(0.,near-back);hi=min(self.total,near+ahead)
        best=(math.inf,near,0.)
        x,y=p[:2]
        for j in range(self.segment(lo),self.segment(hi)+1):
            a=self.p[j];b=self.p[j+1]
            vx,vy=b[0]-a[0],b[1]-a[1]
            norm=self.s[j+1]-self.s[j]
            dot=((x-a[0])*vx+(y-a[1])*vy)/norm
            h=limit(dot,max(0,lo-self.s[j]),min(norm,hi-self.s[j]))
            ds=math.hypot(x-a[0]-h*vx/norm,y-a[1]-h*vy/norm)
            if ds<best[0]:best=(ds,self.s[j]+h,((x-a[0])*vy-(y-a[1])*vx)/norm)
        return best
    def turns(self,span=4.,threshold=30.):
        # Count separated changes of heading; don't count mesh tessellation as a turn.
        sample=self.samples(span)
        heads=[longitude(a,b) for a,b in zip(sample,sample[1:])]
        changes=[math.degrees(angle(a-b)) for a,b in zip(heads[1:],heads)]
        return dict(left=sum(x>=threshold for x in changes),right=sum(x<=-threshold for x in changes),
                    absoluteDeg=round(sum(abs(x) for x in changes)),maxDeg=round(max(map(abs,changes),default=0)))
def move(x,target,step):
    return x+limit(target-x,-step,step)
def target_stations(arc,n,seed):
    rng=np.random.default_rng(seed)
    f=np.linspace(0,1,n)
    f[1:-1]+=rng.uniform(-.24,.24,n-2)/(n-1)
    return [float(v*arc.total) for v in f]

@dataclass
class Pose:
    xyz:list
    yaw:float
    speed:float=0.
    rot:float=0.
    steer:float=0.
    lean:float=0.
def save_run(name,record,trace,path,extra=None):
    if not name.replace('-','').isalnum():raise ValueError('Invalid run ID')
    summary={**record,'id':name,'revision':REV}
    if extra:summary.update(extra)
    filename=RUNS/(name+'.npz')
    np.savez_compressed(filename,pose=np.array(trace,dtype='f8'),path=np.array(path,dtype='f4'))
    summary['trace']=dict(sha256=digest(filename),bytes=filename.stat().st_size)
    write(RUNS/(name+'.json'),summary)
    return summary
