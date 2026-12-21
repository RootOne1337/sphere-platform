"""Filter mobile routes by lateral support and retain signed reference lines for scoring."""
from Field.roads import *
from Field.arc import Arc
import networkx as nx
import random

def level(nav,point,tol=.85):
    z=min(nav.levels(*point[:2]),key=lambda v:abs(v-point[2]),default=None)
    return z if z is not None and abs(z-point[2])<tol else None

def road_nav():
    return Network(NET,"drive",adapter=NET/'journey/ariane-nav.dll')

def sample_roads(mesh,vertices,edges):
    rows=[]
    for e in edges.values():
        p=vertices[e.src];q=vertices[e.dst]
        if e.distance<2 or e.distance>45 or not e.forward or abs(p[2]-q[2])>.25*e.distance:continue
        side=(e.direction[1],-e.direction[0])
        ok=True
        for frac in (.5,.12,.88):
            c=[u+frac*(v-u) for u,v in zip(p,q)]
            t=[c[0]+side[0]*2.48,c[1]+side[1]*2.48,c[2]]
            if level(mesh,t) is None:
                ok=False;break
        if ok:rows.append([*e.src,*e.dst])
    return rows

def graph(mesh,v,e):
    dest=CACHE/'lane-edges.json'
    if not dest.exists():
        t=time.perf_counter();pairs=sample_roads(mesh,v,e)
        write(dest,dict(revision=REV,edges=pairs))
        print('edges',len(pairs),round(time.perf_counter()-t,2),flush=True)
    data=read(dest)
    assert data['revision']==REV
    g=nx.DiGraph()
    for a,b,i,j in data['edges']:
        src=(a,b);dst=(i,j)
        g.add_edge(src,dst,weight=e[src,dst].distance)
    return g

def bends(v,steps):
    headings=[longitude(v[a],v[b])for a,b in zip(steps,steps[1:])]
    return [math.degrees(angle(b-a)) for a,b in zip(headings,headings[1:])]

def candidates(graph,v):
    # A finite set of preselected roads. An unavailable link is never filled with free space.
    anchor=(180,102)
    starts=[(anchor,-1),(anchor,1)]
    rng=random.Random(41191)
    groups=sorted(nx.strongly_connected_components(graph),key=len,reverse=True)
    print('components',list(map(len,groups[:15])),flush=True)
    for group in groups[:14]:
        if len(group)<50:continue
        starts.extend((p,None) for p in rng.sample(sorted(group),min(10,len(group))))
    choices=[]
    for start,forward in starts:
        if start not in graph:continue
        lengths,routes=nx.single_source_dijkstra(graph,start,cutoff=2300)
        valid=[]
        for end,d in lengths.items():
            if d<850:continue
            pts=routes[end]
            if forward and forward*(v[pts[1]][1]-v[start][1])<=0:continue
            angles=np.asarray(bends(v,pts))
            if abs(angles).max()>120:continue
            left=int((angles>30).sum());right=int((angles<-30).sum())
            score=3*min(left,right)+left+right+.7*(d>1050)-abs(d-1420)/1500
            valid.append((score,dict(src=list(start),angle=forward,ref=[list(x)for x in pts],meters=round(d,1),left=left,right=right,top=round(float(abs(angles).max()),1))))
        if valid:choices.append(max(valid,key=lambda s:s[0])[1])
    return choices

def survey():
    verts,edges,m=read_vehicle_paths()
    with road_nav() as mesh:
        g=graph(mesh,verts,edges)
        selected=candidates(g,verts)
        for q in selected[:14]:print({k:v for k,v in q.items()if k!='ref'},flush=True)
        print('n',len(selected))
        write(CACHE/'lane-design.json',selected)
if __name__=='__main__':survey()
