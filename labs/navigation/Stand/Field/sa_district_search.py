"""Second search around visually promising districts when the leading pose is displaced."""
from Field.sa_focus import plane,unique,order_set,LAT,FINE,spaced,ring,grid
import numpy as np
from functools import lru_cache

@lru_cache(maxsize=4)
def offsets(step,n):
    y,x=np.mgrid[-n:n+1,-n:n+1]
    sel=(x*x+y*y<=(n+.25)**2)
    return (np.column_stack((x[sel],y[sel]))*step).astype('f')

def shortlist(rows,evidence,limit,radius):
    mixed=evidence[:,6]*.19+evidence[:,4]*.4+evidence[:,3]*.28+evidence[:,2]*.13
    q=np.stack([rows[np.argsort(-col)[:limit]]for col in (mixed,evidence[:,0],evidence[:,5],evidence[:,3])],1)
    return spaced(q.reshape(-1,6),limit,radius,6.)

def extend(scene,sw,seeds,step=2.,n=3):
    places=spaced(seeds,8,4.,8.)
    cloud=plane(scene,grid(places,offsets(step,n)))
    values,r,_=order_set(scene,sw,cloud,144,LAT,3)
    mid=shortlist(values,r,12,1.42)
    trials=plane(scene,grid(mid,ring(.73,True)))
    values,r,_=order_set(scene,sw,trials,216,FINE[::2],2)
    peaks=shortlist(values,r,9,.63)
    options=plane(scene,grid(peaks,ring(.34,True)))
    v,t,_=order_set(scene,sw,options,320,FINE[::2],1)
    return shortlist(v,t,8,.50)
