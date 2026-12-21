"""Road-free multi-goal test routes from component graphs, selected before applying a controller."""
from Field.blocks import *
from scipy.sparse.csgraph import connected_components
from scipy.signal import find_peaks
from Field import pedestrian as foot_controller

class Paths:
    def __init__(self,nav,surface,center,extent=520,step=.56,margin=7.,radius=.73):
        clear,lo,road=raster(surface,center,extent,step,margin)
        # Keep a buffer to the curb and account for rasterization uncertainty.
        padded=np.pad(clear>=radius,1)
        i,j=np.where(padded)
        if not len(i):raise ValueError('No pavement')
        candidates=np.column_stack([(j-1)*step+lo[0],(i-1)*step+lo[1]])
        z=np.array([min(nav.levels(x,y),key=lambda d:abs(center[2]-d),default=-1.e4)for x,y in candidates])
        good=abs(z-center[2])<margin+.5
        i,j,z=i[good],j[good],z[good]
        coords=candidates[good];self.points=np.column_stack([coords,z])
        idx=np.full_like(padded,-1,dtype='i4')
        idx[i,j]=np.arange(len(i))
        self.clearance=clear[i-1,j-1]
        self.center=center
        self.step=step
        rows=[];cols=[];cost=[]
        for di,dj in [(0,1),(1,0),(1,1),(1,-1)]:
            ne=idx[i+di,j+dj]
            mask=ne>=0
            if di and dj:mask&=(idx[i+di,j]>=0)&(idx[i,j+dj]>=0)
            take=np.flatnonzero(mask)
            near=ne[take]
            same=abs(z[take]-z[near])<step*.61
            a,b=take[same],near[same]
            width=np.minimum(self.clearance[a],self.clearance[b])
            price=math.hypot(di,dj)*step*(1.+.45/width**2)
            rows.extend([a,b]);cols.extend([b,a]);cost.extend([price,price])
        self.weights=csr_matrix((np.hstack(cost),(np.hstack(rows),np.hstack(cols))),shape=(len(i),len(i)))
        n,self.labels=connected_components(self.weights,directed=False)
        self.sizes=np.bincount(self.labels)
        self.nearest=cKDTree(self.points)
    def extreme(self,a):
        d,p=dijkstra(self.weights,indices=a,return_predecessors=True)
        d[~np.isfinite(d)]=-1
        b=int(d.argmax())
        return b,d,p
    def travel(self,p,a,b):
        route=[b]
        while route[-1]!=a:
            q=int(p[route[-1]])
            if q<0:raise ValueError('Disconnected destinations')
            route.append(q)
        line=self.points[route[::-1]]
        xyz=gaussian_filter1d(line,1.08,axis=0,mode='nearest')
        xyz[[0,-1]]=line[[0,-1]]
        return Arc(xyz)
    def plan(self,goals):
        tol,indices=self.nearest.query(goals)
        if tol.max()>1.1:raise ValueError('Goal outside corridor')
        if len(set(self.labels[indices]))!=1:raise ValueError('No connected sidewalk path')
        line=[];stops=[0.]
        for a,b in zip(indices,indices[1:]):
            d,p=dijkstra(self.weights,indices=a,return_predecessors=True)
            arc=self.travel(p,a,b)
            line.extend(arc.p if not line else arc.p[1:])
            stops.append(arc.total+stops[-1])
        return Arc(line),stops
    def discover(self,limit=6):
        for label in np.argsort(-self.sizes)[:limit]:
            if self.sizes[label]<450:continue
            base=np.flatnonzero(self.labels==label)
            a,_,_=self.extreme(int(base[0]))
            b,d,p=self.extreme(a)
            if d[b]<410:continue
            line=self.travel(p,a,b)
            az=np.unwrap([line.heading(q,5.) for q in np.arange(0.,line.total,1.)])
            turns=np.abs(np.degrees(az[6:]-az[:-6]))
            yield dict(component=int(label),size=int(len(base)),start=line.p[0],end=line.p[-1],
                 span=scale(line.total),turns=len(find_peaks(turns,distance=14,height=27.)[0]))
def atlas():
    blocks=sorted(read(CACHE/'blocks.json'),key=lambda a:-a['span'])
    result=[]
    with walking_mesh()as nav,pavement(nav)as surface:
        for district in blocks:
            if district['span']<340.:continue
            i=district['id'];t=time.perf_counter()
            graph=Paths(nav,surface,district['center'])
            paths=list(graph.discover())
            del graph
            for a in paths:a.update(district=i,center=district['center'])
            result.extend(paths)
            print(i,scale(time.perf_counter()-t),[(round(v['span']),v['turns'])for v in paths],flush=True)
            write(CACHE/'potential.json',result)
if __name__=='__main__':atlas()
