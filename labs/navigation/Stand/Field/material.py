"""Plan along interior material ridges, keeping a buffer from the kerb where possible."""
from Field.quarter import *
from scripts.pilot.world_map_lab.pedestrian_corridor import source_masks
from scipy import ndimage
import cv2

def material_line(nav,surface,arc,goals,crossings,resolution=.175):
    # Local surface raster on the layer of the tested neighbourhood. Collision is rechecked in 3D.
    z=np.asarray(arc.p)
    low=z.min(0)-[4,4,.55];high=z.max(0)+[4,4,.55]
    gap=high-low
    spacing=max(resolution,max(gap[:2])/2040)
    mask,drive,_=source_masks(surface,[*low,*high],spacing=spacing)
    for crossing in crossings:
        center=np.rint((crossing[:,:2]-low[:2])/spacing*16).astype('i4')
        cv2.polylines(mask,[center],False,1,max(1,int(1./spacing)),shift=4)
    dist=ndimage.distance_transform_edt(mask)*spacing
    n=math.ceil(arc.total/.36)
    s=np.linspace(0,arc.total,n+1)
    raw=np.array([arc.at(d)for d in s])
    inward=np.zeros_like(raw)
    for k,d in enumerate(s):
        p=raw[k];a=arc.heading(d,1.40)
        normal=np.array([math.sin(a),-math.cos(a)])
        ext=[]
        for sign in (-1,1):
            t=p[:2]+.95*normal*sign
            q=movement_step(nav,p,t,'walk')['position']
            ext.append(limit(float(np.dot(normal,q[:2]-p[:2])*sign),0.,.95))
        offsets=np.linspace(-ext[0]*.85,ext[1]*.85,15)
        cand=p[:2]+offsets[:,None]*normal
        ij=np.rint((cand-low[:2])/spacing).astype(int)
        risk=dist[ij[:,1],ij[:,0]]
        cap=np.minimum(ext[0]+offsets,ext[1]-offsets)
        score=np.minimum(risk,.95)+.47*np.minimum(cap,.72)-.22*np.abs(offsets)
        inward[k,:2]=normal*offsets[score.argmax()]
    points=raw+gaussian_filter1d(inward,1.7,axis=0)
    points[:,:2]=gaussian_filter1d(points[:,:2],1.06,axis=0,mode='nearest')
    stops=np.min(np.abs(s[:,None]-np.array(goals)),axis=1)
    points=raw+(points-raw)*np.minimum(1,stops[:,None]/1.3)
    guide=Arc(points)
    return guide,[float(np.interp(g,s,cumulative(points))) for g in goals]

def course(nav,surface):
    src,crossings=path_guide()
    ar=Arc(src.p+src.p[-2::-1])
    goals=target_stations(ar,10,10204)
    goals[5]=src.total
    arc,marks=material_line(nav,surface,ar,goals,crossings)
    return arc,marks,crossings

if __name__=='__main__':
    with walking_mesh()as nav,original_surface(nav)as surface:
        arc,stops,crossings=course(nav,surface)
        follow(nav,surface,arc,stops,crossings,'material')
