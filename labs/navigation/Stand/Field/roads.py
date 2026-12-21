"""Read the local vehicle paths and check the extended fields against the map and adjacency."""
from Field import *
import struct
import collections
from typing import NamedTuple
from scripts.pilot.world_map_lab.world_navmesh import Network

class Edge(NamedTuple):
    src: tuple
    dst: tuple
    source_nav: tuple
    center: tuple
    direction: tuple
    forward: int
    backward: int
    alignment: float
    lateral: float
    distance: float
    flags: int

def read_vehicle_paths():
    vertices={}; joins={}; nav={};raw={}; source={}
    for path in sorted((MOBILE/'data/routes').glob('*.dat')):
        blob=path.read_bytes()
        if len(blob)<28: continue
        signature,version,count,vehicles,peds,m,l=struct.unpack_from('<7I',blob)
        if not count:continue
        tile=int(path.stem[5:])
        if (signature,version)!=(0xffffffff,0x34414c46) or count!=vehicles+peds:
            raise ValueError(f'Unexpected path header in {tile}')
        if len(blob)!=1184+44*count+24*m+10*l:raise ValueError(f'Bad tile length {tile}')
        start=28+44*count; links=start+24*m; metadata=links+4*l+768
        raw[tile]=(blob,links,metadata,l)
        source[tile]=digest(path)
        for j in range(vehicles):
            off=28+44*j
            link,a,i=struct.unpack_from('<3H',blob,off+16)
            if (a,i)!=(tile,j):raise ValueError('vertex ID mismatch')
            xyz=tuple(x/8 for x in struct.unpack_from('<3i',blob,off+28))
            flags=struct.unpack_from('<I',blob,off+24)[0]
            if link+(flags&15)>l:raise ValueError('link offset')
            vertices[tile,j]=xyz
            joins[tile,j]=(link,flags)
        for j in range(m):
            off=start+24*j
            a,i,dx,dy,flags=struct.unpack_from('<HHbbI',blob,off+4)
            x,y=struct.unpack_from('<ii',blob,off+16)
            nav[tile,j]=((a,i),(x/8,y/8),(dx/100,dy/100),flags)
    edges={}
    rejected=collections.Counter()
    for key,p in vertices.items():
        tile,j=key
        first,flags=joins[key]
        blob,links,metadata,l=raw[tile]
        for k in range(first,first+(flags&15)):
            dst=struct.unpack_from('<HH',blob,links+4*k)
            idx,a=struct.unpack_from('<HH',blob,metadata+4*k)
            if dst not in vertices or (a,idx) not in nav:
                rejected['unresolved']+=1;continue
            q=vertices[dst];target,center,(vx,vy),nf=nav[a,idx]
            if target not in (key,dst):
                rejected['differentTarget']+=1;continue
            distance=xy(p,q)
            if distance<.1 or math.hypot(vx,vy)<.1:
                rejected['empty']+=1;continue
            dx=(q[0]-p[0])/distance;dy=(q[1]-p[1])/distance
            dot=dx*vx+dy*vy
            right=(nf>>11)&7;left=(nf>>8)&7
            midx=(p[0]+q[0])/2;midy=(p[1]+q[1])/2
            lateral=(center[0]-midx)*dy-(center[1]-midy)*dx
            if (key,dst) in edges:rejected['duplicate']+=1
            if dot<0:right,left=left,right;vx,vy=-vx,-vy
            edges[key,dst]=Edge(key,dst,(a,idx),center,(vx,vy),right,left,abs(dot),lateral,distance,nf)
    return vertices,edges,dict(tiles=len(source),nodes=len(vertices),navis=len(nav),edges=len(edges),rejected=dict(rejected),files=source)

def check():
    verts,edges,meta=read_vehicle_paths()
    print({k:v for k,v in meta.items() if k!='files'})
    print('sample',list(verts.items())[:2],list(edges.values())[:1])
    print('bounds',np.min(list(verts.values()),0),np.max(list(verts.values()),0))
    c=collections.Counter((e.forward,e.backward)for e in edges.values())
    meta['lanes']={str(k):v for k,v in c.items()}
    meta['distance']=stats([e.distance for e in edges.values()])
    meta['angleCos']=stats([e.alignment for e in edges.values()])
    meta['lateralM']=stats([abs(e.lateral) for e in edges.values()])
    meta['noReverse']=sum((e.dst,e.src) not in edges for e in edges.values())
    print('lanes',c,'reverse missing',meta['noReverse'])
    print('dot offset',meta['angleCos'],meta['lateralM'])
    valid=0;zlist=[]
    with Network(NET,'drive',adapter=NET/'journey/ariane-nav.dll') as mesh:
        assert mesh.meta['placementRevision']==REV
        for key,(x,y,z) in verts.items():
            levels=mesh.levels(x,y)
            if levels:
                diff=min(levels,key=lambda h:abs(h-z))-z
                zlist.append(diff);valid+=int(abs(diff)<1.6)
        for e in edges.values():
            if -2920<e.center[0]<-2900 and 2460<e.center[1]<2558 and e.direction[1]>.8:
                print(e.src,e.dst,e.center,e.forward,e.backward,e.direction,e.lateral)
    meta.update(onDrive=valid,hasLevel=len(zlist),diff=stats(zlist),map=REV)
    print(valid,len(verts),len(zlist),stats(zlist))
    save('mobile-road-audit',meta)
if __name__=='__main__':check()
