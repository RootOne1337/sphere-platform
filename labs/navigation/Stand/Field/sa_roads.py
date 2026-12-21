"""Directional paths between free XYZ commands. No recorded route or actor coordinates."""
from Field import *
from Field.lanes import graph,read_vehicle_paths,road_nav,level
from Field.road_marks import PaintMap
from Field.outer import timed_sections,path as measured_path,Axis
from Field.sa_dispatch import dispatch
from Field.sa_solids import volumes
from scipy.spatial import cKDTree
import heapq
from itertools import count

def key(a,b):
    return (*a,*b)if a<b else(*b,*a)

class Streets:
    def __init__(self,mesh,expanded=True,*,survey=None):
        tic=time.perf_counter()
        v,e,meta=read_vehicle_paths()
        g=graph(mesh,v,e)
        self.mesh=mesh
        from Field.sa_connectors import Expanded
        self.paint=(survey or Expanded)(meta)if expanded else PaintMap()
        self.expanded=expanded
        self.v=v
        self.edges=[(a,b)for a,b in g.edges if key(a,b)in self.paint.ids and e[a,b].forward]
        self.regular=len(self.edges)
        if expanded:self.edges+=sorted(self.paint.additional)
        A=np.array([v[a]for a,b in self.edges]);B=np.array([v[b]for a,b in self.edges])
        ds=B-A
        self.length=np.linalg.norm(ds[:,:2],axis=1)
        self.xyz=A;self.dir=ds/self.length[:,None]
        self.yaw=np.arctan2(ds[:,1],ds[:,0])
        # A query near the end of a bridge can be far from the midpoint of
        # its (long) edge. Index subspans, retaining the original directed id.
        n=np.maximum(1,np.ceil(self.length/36.).astype(int))
        idx=self.samples=np.repeat(np.arange(len(A)),n)
        t=(np.arange(len(idx))-np.repeat(np.cumsum(n)-n,n)+.5)/n[idx]
        self.tree=cKDTree(A[idx,:2]+ds[idx,:2]*t[:,None])
        self.succ={};self.pred={}
        for i,(a,b)in enumerate(self.edges):
            self.succ.setdefault(a,[]).append(i)
            self.pred.setdefault(b,[]).append(i)
        self.cost=self.length.copy()
        for k in range(self.regular,len(self.edges)):
            self.cost[k]*=1.10 if 2.48 in self.paint.additional[self.edges[k]]else 1.65
        self.seconds=scale(time.perf_counter()-tic)
        self.links=len(self.edges)
    def attachment(self,p,kind):
        # A destination must lie to the right of a directed centreline on the right floor.
        offsets={'park':(3.76,8.93),'via':(2.48,7.65),'walk':(6.,11.25)}[kind]
        sample=np.array(p,'d');near=np.unique(self.samples[self.tree.query_ball_point(sample[:2],32.)]).tolist()
        if not near:raise ValueError('No mapped vehicle street nearby')
        d=sample-self.xyz[near];u=self.dir[near]
        side=d[:,0]*u[:,1]-d[:,1]*u[:,0]
        along=(d[:,:2]*u[:,:2]).sum(1)
        off=abs(along-along.clip(0.,self.length[near]))
        dz=abs(d[:,2]-along*u[:,2])
        lateral=np.minimum(abs(side-offsets[0]),abs(side-offsets[1]))
        rank=off*2.7+lateral+dz*1.6
        options=[]
        for j in np.argsort(rank):
            if side[j]<.5 or dz[j]>.98 or off[j]>3.5:continue
            if lateral[j]>dict(park=1.38,via=2.18,walk=5.1)[kind]:
                # During a lane change a mark can lie midway between both
                # through-lanes. This only nominates an edge. Dispatch must
                # still attain the point on the checked physical centre path.
                if kind!='via' or not 2.48<=side[j]<=7.65:continue
            options.append((int(near[j]),float(along[j]),float(rank[j])))
            if len(options)>=4:break
        if not options:raise ValueError('No reliable '+kind+' anchor on a directed road')
        return options

    def connection(self,i,j):
        if i==j:return [i]
        target=self.xyz[j,:2]
        seq=count();q=[(0.,next(seq),0.,i)]
        distance={i:0.};parent={}
        while q:
            _,_,d,k=heapq.heappop(q)
            if k==j:
                route=[j]
                while route[-1]!=i:route.append(parent[route[-1]])
                return route[::-1]
            if d!=distance[k]or d>12000:continue
            a,b=self.edges[k]
            for t in self.succ.get(b,()):
                if self.edges[t][1]==a:continue
                turn=angle(self.yaw[t]-self.yaw[k])
                if abs(turn)>2.10:continue
                cost=d+self.cost[k]+(min(9.,abs(turn)*4.5)if abs(turn)>.43 else 0.)
                if cost>=distance.get(t,math.inf):continue
                distance[t]=cost;parent[t]=k
                h=xy(target,self.xyz[t])
                heapq.heappush(q,(cost+h,next(seq),cost,t))
        raise ValueError('No legal turn sequence found')
    def extended(self,chain,backwards,distance):
        out=[];t=chain[0 if backwards else -1]
        while distance>0:
            a,b=self.edges[t]
            nxt=self.pred.get(a,())if backwards else self.succ.get(b,())
            if not nxt:break
            best=min(nxt,key=lambda k:abs(angle(self.yaw[k]-self.yaw[t])))
            if abs(angle(self.yaw[best]-self.yaw[t]))>.50 or best in chain or best in out:break
            distance-=self.length[best];t=best;out.append(t)
        return out[::-1]if backwards else out

    def centre(self,bike,goals):
        if not 1<=len(goals)<=32:raise ValueError('Goal count')
        options=[self.attachment(bike,'park')]
        options.extend(self.attachment(p,'via')for p in goals[:-1])
        options.append(self.attachment(goals[-1],'walk'))
        ids=[group[0]for group in options]
        chain=[ids[0][0]]
        for (src,x,_),(dst,y,_)in zip(ids,ids[1:]):
            if src==dst and y<x:raise ValueError('Reversed points within one link')
            chain.extend(self.connection(src,dst)[1:])
        if self.length[chain].sum()>9000:raise ValueError('Road request exceeds current limit')
        head=self.extended(chain,True,max(0.,14.-ids[0][1]))
        tail=self.extended(chain,False,max(0.,11.+ids[-1][1]-self.length[chain[-1]]))
        use=head+chain+tail
        if len(set(use))!=len(use):raise ValueError('Repeated directed segment requires separate legs')
        return [self.edges[use[0]][0]]+[self.edges[i][1]for i in use]

    def road(self,bike,goals):
        nodes=self.centre(bike,goals)
        ref,survey,segments=self.paint.trace(nodes,self.v,self.mesh)
        if self.expanded:
            from Field.sa_connectors import construct
            line,parts,kind=construct(self.mesh,ref,segments)
        else:
            parts=timed_sections(segments,ref.total)
            line=measured_path(self.mesh,ref,parts)
            kind='legacy'
        meta=dict(revision=REV,nodes=[list(k)for k in nodes],sections=parts,kind=kind)
        if self.expanded:meta['survey']=self.paint.identity
        return line,meta
    def solve(self,nav,surface,origin,vehicles,goals):
        start=time.perf_counter()
        check(origin,vehicles,goals)
        options=[];lost=[]
        for i,bike in enumerate(vehicles):
            if xy(bike,origin)>25.:continue
            try:
                line,axis=self.road(bike,goals)
                trip,ride,meta=dispatch(nav,surface,{'network':line},origin,[bike],goals)
                meta.update(vehicleIndex=i,axis=axis,source='mobile directed links and paint survey')
                options.append((trip,ride,meta))
            except ValueError as ex:lost.append(str(ex))
        if not options:raise ValueError('No connected road '+str(lost[:5]))
        trip,ride,meta=min(options,key=lambda x:x[2]['estimate'])
        meta.update(planning=scale(time.perf_counter()-start),alternatives=len(options))
        return trip,ride,meta

def check(origin,vehicles,goals):
    if not 1<=len(goals)<=32 or not 1<=len(vehicles)<=256:raise ValueError('Invalid trip size')
    p=np.asarray([origin,*vehicles,*goals],'d')
    if p.shape!=(1+len(vehicles)+len(goals),3)or not np.isfinite(p).all():raise ValueError('Invalid trip coordinates')

def audit(data,mesh):
    if data['label']=='network':
        source=data['meta']['axis']
        if source['revision']!=REV:raise ValueError('Road version changed')
        v,e,meta=read_vehicle_paths()
        nodes=[tuple(k)for k in source['nodes']]
        if any((a,b)not in e or not e[a,b].forward for a,b in zip(nodes,nodes[1:])):raise ValueError('Unknown road')
        from Field.sa_connectors import Expanded,lanes
        if 'bridgeSurvey'in source:
            from Field.sa_crossings import Paint,Surface
            mesh=Surface(mesh)
            paint=Paint(meta)
        else:paint=Expanded(meta)if 'survey'in source else PaintMap()
        if 'survey'in source and source['survey']!=paint.identity:raise ValueError('Different paint survey')
        ref,survey,splits=paint.trace(nodes,v,mesh)
        if source.get('kind')=='tapered':
            from Field.sa_corridors import transitions
            sections=transitions(splits,ref.total)
        else:sections=(lanes if source.get('kind')=='connector'else timed_sections)(splits,ref.total)
        if sections!=source['sections']:raise ValueError('Road geometry changed')
        return dict(road=ref.p,sections=sections),survey
    else:
        from Field.strip import observe
        road=read(RUNS/(data['label']+'.json'))
        return road,observe(road['survey'],mesh)[1]
