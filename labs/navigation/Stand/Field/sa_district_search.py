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

def skyline(scene,sw,seeds):
    # Keep multiple heights and bring the most promising silhouette votes to
    # sub-metre precision. The appearance score alone never starts a journey.
    anchor=plane(scene,seeds[:320])
    v,t,_=order_set(scene,sw,anchor,144,LAT,2)
    peers=spaced(np.vstack((anchor[:8],shortlist(v,t,32,1.4))),21,.85,6.)
    q=plane(scene,grid(peers,ring(.49,True)))
    c,r,_=order_set(scene,sw,q,256,FINE[::2],2)
    values=shortlist(c,r,16,.47)
    fine=plane(scene,grid(values[:6],ring(.22,True)))
    v,t,_=order_set(scene,sw,fine,384,FINE,1)
    return spaced(np.vstack((shortlist(v,t,5,.38),values[:6],anchor[:6])),10,.42,3.)
