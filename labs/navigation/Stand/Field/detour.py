"""Repair short breaks between sidewalk components using a local search over measured ground.
All destination coordinates are fixed. Water, carriageways and collision gaps are forbidden.
"""
from Field.footprint import *
from scipy.sparse.csgraph import dijkstra
from scipy.sparse import csr_matrix
from scipy.ndimage import distance_transform_edt,gaussian_filter1d
from Field.material import source_masks
from Field.pedestrian import surface_kind
from Field.arc import Arc,cumulative
from Field.support import verify as inspect_feet
from collections import Counter

STEP=.21
BORDER=5.8
GUARD=.33
def region(nav,surface,base,step=STEP,border=BORDER,tiles=None):
    path=np.array(base.samples(.25))
    low=path.min(0)-[border,border,.8];high=path.max(0)+[border,border,.8]
    if tiles is not None:low[:2]=np.floor(low[:2]/step)*step
    foot,road,_=source_masks(surface,[*low,*high],spacing=step)
    if road.size>230000:raise ValueError('Local patch too large')
    iy,ix=np.where((distance_transform_edt(np.pad(road==0,1))[1:-1,1:-1]*step)>.30)
    p=np.c_[low[0]+ix*step,low[1]+iy*step]
    dist,near=cKDTree(path[:,:2]).query(p)
    take=dist<border
    iy,ix,p,dist,near=[a[take]for a in (iy,ix,p,dist,near)]
    ref=path[near,2]
    h=np.array([min(nav.levels(x,y),key=lambda q:abs(q-z),default=-1.e4)for (x,y),z in zip(p,ref)])
    sel=abs(h-ref)<.52
    points=np.c_[p[sel],h[sel]];iy,ix,dist=iy[sel],ix[sel],dist[sel]
    if not len(points):raise ValueError('No valid local floor')
    if tiles is None:
        scene=sc.Scene((low[0]-1.,high[0]+1.,low[1]-1.,high[1]+1.),REV,texture_limit=96)
        org=points.astype('f');org[:,2]+=.70
        vec=np.zeros_like(org);vec[:,2]=-1.
        _,depth=scene.sample(org,vec)
        delta=depth-.70
        del scene
    else:delta=points[:,2]-tiles.support(points,step)
    valid=np.zeros_like(road,dtype=bool);valid[iy,ix]=abs(delta)<.34
    clearance=distance_transform_edt(np.pad(valid,1))[1:-1,1:-1]*step
    # Prefer the same walking material, wider support and less deviation, in that order.
    weight=1.+.38*(foot[iy,ix]==0)+.028*dist**2+1.8*abs(delta)**2
    return dict(points=points,ij=(iy,ix),weight=weight,clear=clearance,valid=valid,step=step,base=base,
                floor=points[:,2]-delta,foot=foot)

def search(area,extra,guard=GUARD):
    step=area['step'];points=area['points'];iy,ix=area['ij']
    valid=area['valid'].copy()
    if extra:
        d,_=cKDTree(np.array(extra)[:,:2]).query(points[:,:2]);close=d<.22
        valid[iy[close],ix[close]]=False
    free=distance_transform_edt(np.pad(valid,1))[1:-1,1:-1]*step
    ok=free[iy,ix]>=guard
    iy=iy[ok]+1;ix=ix[ok]+1
    pts=points[ok];z=area['floor'][ok]
    if not len(pts):raise ValueError('No safe floor area')
    index=np.pad(np.full_like(valid,-1,dtype='i4'),1,constant_values=-1)
    index[iy,ix]=np.arange(len(pts))
    price=area['weight'][ok]+.42/free[iy-1,ix-1].clip(.11)**2
    rows=[];cols=[];cost=[]
    for di,dj in [(1,0),(0,1),(1,1),(1,-1)]:
        neighbours=index[iy+di,ix+dj]
        use=neighbours>=0
        if di and dj:use&=(index[iy+di,ix]>=0)&(index[iy,ix+dj]>=0)
        a=np.flatnonzero(use)
        b=neighbours[a]
        safe=(abs(z[a]-z[b])<.21)&(abs(pts[a,2]-pts[b,2])<.21)
        a,b=a[safe],b[safe]
        value=(price[a]+price[b])*.5*math.hypot(di,dj)*step
        rows.extend([a,b]);cols.extend([b,a]);cost.extend([value,value])
    graph=csr_matrix((np.hstack(cost),(np.hstack(rows),np.hstack(cols))),shape=(len(pts),len(pts)))
    base=area['base'];start=base.p[0];goal=base.p[-1]
    tol,(a,b)=cKDTree(pts).query([start,goal])
    if max(tol)>.43:raise ValueError('Connector exceeds support radius')
    _,prev=dijkstra(graph,indices=a,return_predecessors=True)
    chain=[b]
    while chain[-1]!=a:
        j=int(prev[chain[-1]])
        if j<0:raise ValueError('No foot-width passage')
        chain.append(j)
    q=pts[chain[::-1]].copy()
    q=gaussian_filter1d(q,1.58,axis=0,mode='nearest')
    q[0]=start;q[-1]=goal
    return Arc(q)

def patch(nav,surface,original,tiles=None):
    area=region(nav,surface,original,tiles=tiles)
    extra=[]
    for _ in range(4):
        local=search(area,extra)
        attempts,loc=inspect_segment(local,nav,surface,spacing=.17)
        if not attempts:return local
        extra.extend((loc[i]+loc[i+1])*.5 for i,_ in attempts)
    raise ValueError('Local passage check failed')

def splice(nav,surface,arc,marks,graph,debug=False,tiles=None):
    findings,raw=inspect_segment(arc,nav,surface)
    ds=np.linspace(0.,arc.total,len(raw))
    ids=graph.nearest.query(raw)[1]
    support=np.asarray(graph.weights.getnnz(axis=1)).ravel()[ids]>0
    findings.extend((j,'width')for j in np.flatnonzero(~support))
    risks=sorted(set(ds[j]for j,m in findings))
    diagnostics=dict(detected=dict(Counter(m for j,m in findings)),repairs=[])
    if not risks:return arc,marks,diagnostics
    line=[];stops=[0.]
    for start,end in zip(marks,marks[1:]):
        spans=[]
        for d in risks:
            if d<start or d>end:continue
            u=max(start,d-4.);v=min(end,d+4.)
            if spans and u-spans[-1][1]<2.5:spans[-1][1]=v
            else:spans.append([u,v])
        def segment(u,v):
            if v-u<.0005:return []
            return [arc.at(u)]+[p for s,p in zip(arc.s,arc.p)if u<s<v]+[arc.at(v)]
        head=start;leg=[]
        for u,v in spans:
            leg.extend(segment(head,u))
            original=Arc(segment(u,v))
            if debug:print('repair',scale(u),scale(v),np.round(original.p[0],2),np.round(original.p[-1],2),flush=True)
            local=patch(nav,surface,original,tiles)
            diagnostics['repairs'].append(dict(begin=scale(u),end=scale(v),length=scale(local.total)))
            leg.extend(local.p);head=v
        leg.extend(segment(head,end))
        part=Arc(leg)
        stops.append(stops[-1]+part.total)
        line.extend(part.p)
    return Arc(line),stops,diagnostics

def repair(nav,surface,graph,goals,debug=False,tiles=None):
    coarse=graph.plan(goals)
    overlay=verified(graph)
    try:preferred=graph.plan(goals)
    except ValueError:preferred=coarse
    arc,marks,diagnostics=splice(nav,surface,*preferred,graph,debug,tiles=tiles)
    reports=dict(mask=overlay,**diagnostics)
    return arc,marks,reports

def trial(nav,surface,k,n):
    name=number(k,n);fixture=read(RUNS/f'{name}.json')
    tick=time.perf_counter();graph=Paths(nav,surface,fixture['design']['center'])
    try:arc,marks,reports=repair(nav,surface,graph,fixture['request'],True)
    except ValueError as ex:
        print(name,'refused',str(ex),flush=True);return
    reports['seconds']=scale(time.perf_counter()-tick)
    print(name,len(reports['repairs']),reports['detected'],reports['seconds'],flush=True)
    def create(a,b):
        w=Walker(a,b);w.slide=True
        return w
    trace,summary=physical(nav,arc,marks,create)
    audit_=audit(surface,[row[1:4]for row in trace],stride=3)
    print(name,summary['result'],len(summary['visits']),summary['distance'],audit_['meters'],flush=True)
    save_run('detour-'+name,summary,trace,arc.p,dict(surfaces=audit_,design=fixture['design'],request=fixture['request'],safety=reports))
    inspect_feet('detour-'+name)
if __name__=='__main__':
    with walking_mesh()as nav,pavement(nav)as surface:
        for i in list(map(int,sys.argv[1:]))or[18,4]:
            k,n,_=next(row for row in SCENARIOS if row[0]==i)
            trial(nav,surface,k,n)
