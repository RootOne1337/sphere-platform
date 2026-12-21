"""Batch the unchanged point and lane tests required before a departure."""
from Field import *
from numba import njit
from Field.lanes import level
from scripts.pilot.world_map_lab.world_navmesh import Network

@njit(cache=True,nogil=True)
def project_points(p,s,unit,ds,normal,vertex,places):
    side=np.empty(len(places))
    chain=np.empty(len(places))
    for k in range(len(places)):
        error=np.inf
        index=0;t=0.;x=0.;y=0.
        for j in range(len(ds)):
            dx=places[k,0]-p[j,0]
            dy=places[k,1]-p[j,1]
            proj=min(ds[j],max(0.,dx*unit[j,0]+dy*unit[j,1]))
            rx=dx-unit[j,0]*proj
            ry=dy-unit[j,1]*proj
            dist=rx*rx+ry*ry
            if dist<error:
                index=j;t=proj;x=rx;y=ry;error=dist
        if t>ds[index]-.00001:
            nx=vertex[index+1,0];ny=vertex[index+1,1]
        elif t<.00001:
            nx=vertex[index,0];ny=vertex[index,1]
        else:
            nx=normal[index,0];ny=normal[index,1]
        side[k]=np.sign(x*nx+y*ny)*math.sqrt(error)
        chain[k]=s[index]+t
    return side,chain

def lateral(axis,places):
    if not np.isfinite(places).all():raise ValueError('Non-finite lane query')
    return project_points(axis.p,axis.s,axis.unit,axis.ds,axis.normal,axis.vertex,np.ascontiguousarray(places[:,:2],'d'))

@njit(cache=True,nogil=True)
def road_levels(query,handle,points,tol):
    out=np.empty(64,np.float32)
    result=np.zeros(len(points),np.bool_)
    for j in range(len(points)):
        n=query(handle,np.float32(points[j,0]),np.float32(points[j,1]),out.ctypes,len(out))
        if n<0 or n>len(out):raise RuntimeError('Level lookup failed')
        for k in range(n):
            if abs(np.float64(out[k])-points[j,2])<tol:
                result[j]=True
                break
    return result

def supported(mesh,points):
    points=np.ascontiguousarray(points,'d')
    if points.ndim!=2 or points.shape[1]!=3 or not np.isfinite(points).all():raise ValueError('Invalid support query')
    # Supplementary bridge layers and test doubles must retain their own dispatch.
    if type(mesh)is not Network:
        if hasattr(mesh,'supported_batch'):return mesh.supported_batch(points)
        return np.array([level(mesh,r)is not None for r in points])
    if not mesh.handle:raise ValueError('Closed road network')
    return road_levels(mesh.dll.query_levels,mesh.handle,points,.85)

def prime(mesh):
    from Field.arc import Arc
    from Field.outer import Axis
    points=np.array([[0.,0.,0.],[1.,0.,0.]])
    supported(mesh,points)
    lateral(Axis(Arc(points)),points)

def points_at(arc,at):
    p=np.asarray(arc.p)
    s=np.asarray(arc.s)
    index=(np.searchsorted(s,at,side='right')-1).clip(0,len(s)-2)
    start=p[index]
    ratio=((at-s[index])/(s[index+1]-s[index])).clip(0.,1.)
    return start+(p[index+1]-start)*ratio[:,None]

def samples(arc,step,width=None):
    t=np.linspace(0.,arc.total,1+math.ceil(arc.total/step))
    p=points_at(arc,t)
    if width is None:return p
    change=points_at(arc,np.minimum(t+.5*width,arc.total))-points_at(arc,np.maximum(t-.5*width,0.))
    return p,np.arctan2(change[:,1],change[:,0]),t

def reference(streets,meta):
    nodes=tuple(tuple(k)for k in meta['axis']['nodes'])
    # One entry per immutable street network. Do not retain route histories, and
    # never share geometry across a different road, mesh or paint survey.
    key=(nodes,id(streets.v),id(streets.mesh),id(streets.paint))
    old=getattr(streets,'_road_check',None)
    if old is not None and old[0]==key:return old[1:]
    ref,survey,_=streets.paint.trace(nodes,streets.v,streets.mesh)
    for arr in survey.values():
        if isinstance(arr,np.ndarray):arr.flags.writeable=False
    streets._road_check=(key,ref,survey)
    return ref,survey
