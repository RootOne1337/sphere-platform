"""Evaluate the existing two-source road and seam predicates without Python per probe."""
import math
from functools import lru_cache

from numba import njit
import numpy as np
from Field.sa_decks import CELL
from Field.sa_solids import volumes


@lru_cache(maxsize=1)
def pack(geometry):
    # Preserve Surface.levels order, including near-duplicate suppression.
    keys=np.array(sorted(geometry.tiles),dtype=np.int64)
    rows=[]
    joints=[]
    ptr=[0]
    for key in keys:
        for index,surface in enumerate((geometry.base.tiles,geometry.surface,geometry.seam)):
            for solid,visible,object_id in surface.get(int(key),()):
                rows.append([solid,visible])
                joints.append(object_id if index==2 else -1)
        ptr.append(len(rows))
    return (keys,np.array(ptr,dtype=np.int64),np.array(rows,dtype='d').reshape(-1,2,9),
            np.array(joints,dtype=np.int64),np.ascontiguousarray(volumes().frame[:,:2,:2],dtype='d'),
            int(max(np.diff(ptr),default=0))+64)


@njit(cache=True,nogil=True)
def bounds(keys,ptr,x,y):
    key=math.floor(x/CELL)*65536+math.floor(y/CELL)
    j=np.searchsorted(keys,key)
    if j<len(keys)and key==keys[j]:return ptr[j],ptr[j+1]
    return 0,0


@njit(cache=True,nogil=True)
def height(row,x,y):
    dx=x-row[0];dy=y-row[1]
    u=row[3]*dx+row[4]*dy
    if u<-.00001 or u>1.00001:return np.nan
    v=row[5]*dx+row[6]*dy
    if v<-.00001 or u+v>1.00001:return np.nan
    return row[2]+u*row[7]+v*row[8]


@njit(cache=True,nogil=True)
def plain(keys,ptr,rows,joints,x,y,z):
    a,b=bounds(keys,ptr,x,y)
    for k in range(a,b):
        if joints[k]>=0:break
        h=height(rows[k,0],x,y)
        if abs(h-z)<.15 and abs(h-height(rows[k,1],x,y))<=.145:return True
    return False


@njit(cache=True,nogil=True)
def joint(keys,ptr,rows,joints,frame,x,y,z):
    for col in range(2):
        u=1.35*frame[0,col]
        v=1.35*frame[1,col]
        if plain(keys,ptr,rows,joints,x-u,y-v,z)and plain(keys,ptr,rows,joints,x+u,y+v,z):return True
    return False


@njit(cache=True,nogil=True)
def road(query,handle,points,keys,ptr,rows,joints,axes,capacity):
    scratch=np.empty(64,np.float32)
    merged=np.empty(capacity,np.float64)
    present=np.zeros(len(points),np.bool_)
    for j in range(len(points)):
        x=points[j,0];y=points[j,1];target=points[j,2]
        n=query(handle,np.float32(x),np.float32(y),scratch.ctypes,len(scratch))
        if n<0 or n>len(scratch):raise RuntimeError('Invalid native levels')
        for k in range(n):
            merged[k]=scratch[k]
            if abs(merged[k]-target)<.85:
                present[j]=True
                break
        if present[j]:continue
        lo,hi=bounds(keys,ptr,x,y)
        for k in range(lo,hi):
            h=height(rows[k,0],x,y)
            if not np.isfinite(h):continue
            u=height(rows[k,1],x,y)
            owner=joints[k]
            if not np.isfinite(u)or abs(h-u)>(.145 if owner<0 else .08):continue
            if owner>=0 and not joint(keys,ptr,rows,joints,axes[owner],x,y,h):continue
            distinct=True
            for other in range(n):
                if abs(h-merged[other])<=.08:
                    distinct=False
                    break
            if not distinct:continue
            if abs(h-target)<.85:
                present[j]=True
                break
            merged[n]=h
            n+=1
    return present


def supported(surface,points):
    network=surface.base
    if not network.handle:raise ValueError('Closed road network')
    return road(network.dll.query_levels,network.handle,points,*pack(surface.extra))
