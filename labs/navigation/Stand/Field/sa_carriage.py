"""Height of the visual camera relative to the pavement, never to the navigation polyline."""
import numpy as np


def road_height(scene,points,headings):
    """Project short segments through the reference at both wheel tracks.
    Reject a kerb, a missing surface, an overpass or implausible crossfall.
    Use a lower percentile for paint that sits slightly above the pavement.
    """
    pts=np.asarray(points,'d').reshape(-1,3)
    h=np.broadcast_to(np.array(headings,'d'),(len(pts),))
    f=np.c_[np.cos(h),np.sin(h),np.zeros(len(h))]
    r=np.c_[-np.sin(h),np.cos(h),np.zeros(len(h))]
    # Sample both sides of each wheel, plus the middle of the scooter.
    dx=np.array([-.45,0.,.45])[None,:,None]
    dy=np.array([-.26,-.12,0.,.12,.26])[None,:,None,None]
    samples=pts[:,None,None,:]+dx*f[:,None,None,:]+dy*r[:,None,None,:]
    origins=np.ascontiguousarray(samples.reshape(-1,3),'f')
    directions=np.zeros_like(origins);directions[:,2]=-1.
    _,depth=scene.sample(origins,directions)
    valid=(depth>=.79)&(depth<=2.68)&np.isfinite(depth)
    z=np.where(valid,origins[:,2]-depth,np.nan).reshape(len(pts),5,3)
    mask=np.isfinite(z).all(axis=(1,2))
    bounds=np.ptp(z,axis=1)
    mask&=(bounds.max(axis=1)<.165)
    t=np.sort(z,axis=1)[:,1,:]
    mask&=(abs(t[:,0]-t[:,2])<.315)&(abs(t[:,0]-2.*t[:,1]+t[:,2])<.16)
    return np.where(mask,t.mean(1),np.nan)


def seed(scene,points,yaws,base=1.565):
    g=road_height(scene,points,yaws)
    return np.where(np.isfinite(g),g+base,np.nan)


def downhill(scene,previous,proposal,yaw,grade):
    # A sequence of wheel-height observations is robust to a single raised
    # crossing decal. Do not extrapolate on a different road or floor.
    if not -.245<=grade<-.035:return
    step=float(np.linalg.norm(proposal[:2]-previous[:2]))
    if step<.03 or step>2.2:return
    heights=seed(scene,[previous,proposal],yaw)
    if not np.isfinite(heights).all():return
    if abs(previous[2]-heights[0])>.158:return
    dz=heights[1]-heights[0]
    if abs(dz)>step*.31+.05 or abs(dz-step*grade)>step*.16+.075:return
    if abs(heights[1]-previous[2])>.32*step+.13:return
    point=proposal.copy()
    point[2]=heights[1]
    return point


def parked(scene,points,yaw):
    out=np.asarray(points,'d').copy()
    if hasattr(scene,'sample')and len(out):
        z=seed(scene,out,yaw)
        credible=np.isfinite(z)&(np.abs(z-out[:,2])>.065)&(np.abs(z-out[:,2])<.585)
        out[credible,2]=z[credible]
    return out

def uphill(scene,previous,proposal,yaw,grade):
    # The seated eye rises with the suspension. Lift the candidate by the
    # measured surface difference rather than assuming a constant world Z.
    if not .045<grade<=.245:return
    step=float(np.linalg.norm(proposal[:2]-previous[:2]))
    if step<.03 or step>1.82:return
    a,b=seed(scene,[previous,proposal],yaw)
    if not np.isfinite(a+b) or abs(previous[2]-a)>.145:return
    dz=b-a
    if dz<.012 or dz>step*.31+.035 or abs(dz-step*grade)>step*.135+.045:return
    point=proposal.copy()
    point[2]=b+.78*(previous[2]-a)
    if abs(point[2]-previous[2])>.31*step+.08:return
    return point
