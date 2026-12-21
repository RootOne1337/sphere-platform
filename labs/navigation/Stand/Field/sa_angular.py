"""Subpixel refinement of connected wide sweeps using overlapping cylinders.

A prior heading restricts the image search. It is never a measured edge.
"""
from functools import lru_cache
import cv2,numpy as np,math
from Field import angle,scale
from concurrent.futures import ThreadPoolExecutor

F=538.
@lru_cache(maxsize=3)
def lookup(w,h,field,pitch):
    phi=np.arange(-465,466,dtype='f')[None,:]/F
    z=np.linspace(.13,-.94,126,dtype='f')[:,None]
    a=np.cos(phi);b=np.sin(phi)
    s,c=math.sin(pitch),math.cos(pitch)
    den=c*a+s*z
    f=.5*w/math.tan(math.radians(.5*field))
    u=(w-1)*.5+f*b/den
    v=(h-1)*.5+f*(s*a-c*z)/den
    return cv2.convertMaps(u.astype('f'),v.astype('f'),cv2.CV_16SC2)

def cylinder(im,field,pitch):
    g=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
    a=cv2.remap(g,*lookup(g.shape[1],g.shape[0],field,pitch),cv2.INTER_LINEAR).astype('f')
    a=cv2.GaussianBlur(a,(3,3),.79)
    d=a-cv2.GaussianBlur(a,(0,0),3.,1.5)
    out=d/np.sqrt(.27+cv2.GaussianBlur(d*d,(0,0),4.,2.))
    return out.reshape(63,2,-1).mean(1)

def difference(a,b,gap):
    d=round(gap*F);limit=9
    start=max(0,limit-d);end=min(a.shape[1],a.shape[1]-d-limit)
    if end-start<175:return
    q=a[:,start:end]
    if np.mean(q*q)<.014:return
    field=b[:,start+d-limit:end+d+limit]
    v=cv2.matchTemplate(field,q,cv2.TM_CCOEFF_NORMED)[0]
    j=int(v.argmax())
    if not 1<=j<len(v)-1 or v[j]<.18:return
    curve=2*v[j]-v[j-1]-v[j+1]
    if curve<.006:return
    x=j+np.clip(.5*(v[j+1]-v[j-1])/curve,-.5,.5)
    return (d+x-limit)/F-gap,float(v[j])**2*min(1.,q.shape[1]/500.)

def refine(images,angles,field,pitch):
    n=len(angles)
    with ThreadPoolExecutor(max_workers=3)as workers:
        views=list(workers.map(lambda a:cylinder(a,field,pitch),images))
        def pair(arg):
            i,j,d=arg
            y=difference(views[i],views[j],d)
            if y:return i,j,*y
        pairs=[(i,j,angle(angles[j]-angles[i]))for i in range(n)for j in range(i+1,n)
               if abs(angle(angles[j]-angles[i]))<1.17]
        rows=[x for x in workers.map(pair,pairs)if x]
    if len(rows)<n+4:return angles,dict(used=False,links=len(rows))
    i,j,b,w=map(np.asarray,zip(*rows))
    a=(np.eye(n)[j]-np.eye(n)[i])[:,1:]
    # A small ridge retains unmeasured headings and anchors separate components.
    wt=w.copy()
    for _ in range(5):
        h=np.linalg.solve((a.T*wt)@a+.013*np.eye(n-1),a.T@(wt*b))
        err=abs(a@h-b)
        wt=w/(1.+(err/.0016)**2)
    if np.quantile(err,.85)>.0022 or np.max(abs(h))>.015:
        return angles,dict(used=False,links=len(rows))
    return angles+np.r_[0.,h],dict(used=True,links=len(rows),maxDegrees=scale(math.degrees(np.max(abs(h)))),
                                           p85Degrees=scale(math.degrees(np.quantile(err,.85))))
