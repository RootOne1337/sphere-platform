"""Keep a return journey on its current pass of a shared road.

Select the reference by travel order only. A point on the wrong side must remain
negative even if the reverse copy of the exact road is a perfect geometric fit.
"""
import numpy as np
from numba import njit
from Field.sa_checks import lateral

def revisits(axis):
    return len(set(map(tuple,axis.p)))!=len(axis.p)

@njit(cache=True,nogil=True)
def _nearest(p,s,unit,normal,vertex,point,anchor):
    # Choose the earliest exact tie at entry. Later observations lie within
    # a local window of the previous station, including the corner cut at a
    # junction. Never use a favourable lateral sign, marking or heading to rank.
    lo=0 if anchor<0. else max(0,np.searchsorted(s,anchor-28.)-1)
    hi=len(s)-1 if anchor<0. else min(len(s)-1,np.searchsorted(s,anchor+34.))
    best=1.e80
    station=0.
    side=0.
    for j in range(lo,hi):
        dx=point[0]-p[j,0]
        dy=point[1]-p[j,1]
        ds=s[j+1]-s[j]
        w=min(ds,max(0.,dx*unit[j,0]+dy*unit[j,1]))
        u=s[j]+w
        if anchor>=0. and (u-anchor>34. or u-anchor< -28.):continue
        x=dx-w*unit[j,0]
        y=dy-w*unit[j,1]
        d=x*x+y*y
        if d>=best-1.e-9:continue
        best=d
        if w<1.e-5:n=vertex[j]
        elif w>ds-1.e-5:n=vertex[j+1]
        else:n=normal[j]
        station=u
        side=np.sign(x*n[0]+y*n[1])*np.sqrt(d)
    if best>18.*18.:raise ValueError('Lost reference on a repeated road')
    return side,station

@njit(cache=True,nogil=True)
def _follow(p,s,unit,normal,vertex,points):
    center=np.empty(len(points))
    cursor=-1.
    for k in range(len(points)):
        if k and np.hypot(points[k,0]-points[k-1,0],points[k,1]-points[k-1,1])>5.:
            raise ValueError('Missing observations on a repeated road')
        _,cursor=_nearest(p,s,unit,normal,vertex,points[k],cursor)
        center[k]=cursor
    return center

@njit(cache=True,nogil=True)
def _probe(p,s,unit,normal,vertex,points,anchors):
    side=np.empty(len(points))
    station=np.empty(len(points))
    for k in range(len(points)):
        side[k],station[k]=_nearest(p,s,unit,normal,vertex,points[k],anchors[k%len(anchors)])
    return side,station

class Passage:
    """One history for all footprint points, front and rear included."""
    def __init__(self,axis,centres,*,complete=False):
        self.cursor=None
        if not revisits(axis):return
        centres=np.ascontiguousarray(centres[:,:2],'d')
        if not len(centres) or not np.isfinite(centres).all():raise ValueError('Invalid centre trace')
        self.cursor=_follow(axis.p,axis.s,axis.unit,axis.normal,axis.vertex,centres)
        if complete:
            # One possibly long first or last link plus short extensions at the kerb.
            if self.cursor[0]>axis.s[1]+24. or self.cursor[-1]<axis.s[-2]-35.:
                raise ValueError('Incomplete repeated-road traversal')
    def __call__(self,axis,points,*,take=None):
        if self.cursor is None:return lateral(axis,points)
        anchors=self.cursor if take is None else self.cursor[take]
        if not len(anchors) or len(points)%len(anchors) or not np.isfinite(points).all():
            raise ValueError('Different footprint trace')
        return _probe(axis.p,axis.s,axis.unit,axis.normal,axis.vertex,
                      np.ascontiguousarray(points[:,:2],'d'),anchors)
