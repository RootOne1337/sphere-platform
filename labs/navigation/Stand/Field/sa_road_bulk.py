"""Batch road geometry queries on immutable grids. Retain the scalar angle convention."""
import math
import numpy as np
from Field.sa_checks import points_at,supported

def axes(arc,t,width):
    p=points_at(arc,t)
    delta=points_at(arc,np.minimum(t+width/2.,arc.total))-points_at(arc,np.maximum(t-width/2.,0.))
    h=np.fromiter(map(math.atan2,delta[:,1],delta[:,0]),'d',count=len(t))
    return p,np.column_stack([np.sin(h),-np.cos(h),np.zeros_like(t)])

def borders(mesh,p,normal):
    if p.shape!=normal.shape or p.ndim!=2 or p.shape[1]!=3 or not np.isfinite(normal).all():
        raise ValueError('Invalid road cross-section')
    # The original inside-out search stops at the first positive sample on
    # either side. Batch the unmatched points only. Retain the terminal
    # sentinel when no surface is confirmed, even beyond the centre.
    for sign in (-1.,1.):
        result=np.full(len(p),-2.*sign,'d')
        active=np.arange(len(p))
        for radius in (.84,.64,.42,.20,0.,-.25,-.50,-.75,-1.,-1.25,-1.50,-1.75):
            if not len(active):break
            offset=sign*radius
            ok=supported(mesh,p[active]+normal[active]*offset)
            result[active[ok]]=offset
            active=active[~ok]
        yield result
