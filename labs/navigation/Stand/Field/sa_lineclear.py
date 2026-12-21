"""Search for small, supported offsets near a rejected road footprint.

Keep the command endpoints and the nine-point support rule unchanged. A missing
driving surface is never filled or inferred from the planned direction.
"""
from Field import *
from Field.arc import Arc
from Field.sa_passage import Passage
from Field.sa_checks import samples,reference,supported
from Field.sa_clearance import shape,passes,Axis,BIKE,HALF
from Field.sa_solids import volumes
from Field.lanes import level
from scipy.ndimage import gaussian_filter1d,maximum_filter1d

PROBES=[(u,v)for u in (0.,-BIKE['size'][1]/2,BIKE['size'][1]/2)for v in (0.,-HALF,HALF)]

def basis(ride,step=.39):
    p,h,t=samples(ride,step,1.6)
    return p,np.c_[np.cos(h),np.sin(h),np.zeros(len(h))],np.c_[np.sin(h),-np.cos(h),np.zeros(len(h))],t

def covered(mesh,p,front,right):
    good=np.ones(len(p),bool)
    for u,v in PROBES:
        ids=np.flatnonzero(good)
        if not len(ids):break
        q=p[ids]+front[ids]*u+right[ids]*v
        good[ids]=supported(mesh,q)
    return good

def paint_bound(streets,meta,xyz,track,take):
    ref,survey=reference(streets,meta)
    axis=Axis(ref)
    offset,s=Passage(axis,track)(axis,xyz,take=take)
    u=survey['s']
    j=np.rint((s-u[0])/(u[1]-u[0])).astype(int).clip(0,len(u)-1)
    return offset-np.where(survey['centerKnown'][j],np.maximum(0.,survey['axis'][j]),0.)

def alternatives(streets,ride,meta):
    mesh=streets.mesh
    p,along,right,t=basis(ride)
    gap=np.flatnonzero(~covered(mesh,p,along,right))
    if not len(gap)or len(gap)>240:return
    # The road graph may be coarser than the physical slope on a bridge.
    # Snap to the closest plane only within the existing height tolerance.
    support=np.flatnonzero(maximum_filter1d(np.isin(np.arange(len(p)),gap),35))
    dz=np.zeros(len(p))
    for j in support:
        z=level(mesh,p[j])
        if z is not None:dz[j]=z-p[j,2]
    dz=gaussian_filter1d(dz,3.8)*np.minimum(1.,np.minimum(t,ride.total-t)/5.)
    if np.max(abs(dz))>.10:
        p[:,2]+=dz
        gap=np.flatnonzero(~covered(mesh,p,along,right))
        if not len(gap):
            # Do not move horizontal vertices for a vertical correction. Even
            # resampling an unchanged bend can create a false curvature spike.
            original=np.array(ride.p)
            original[:,2]+=np.interp(ride.s,t,dz)
            yield Arc(original),dict(height=scale(np.max(abs(dz))),offset=0.,verticalOnly=True)
            return
    if t[gap[0]]<1.6 or ride.total-t[gap[-1]]<1.6:return
    dist=np.arange(1,21)*.16
    lateral_range=np.ravel(np.c_[-dist,dist])
    # Choose the least shift which clears all nine contacts plus the near side
    # of the central marking. Keep the sign constant within a connected gap.
    shift=np.zeros(len(t))
    for block in np.split(gap,np.flatnonzero(np.diff(gap)>5)+1):
        centres=p[block]
        delta=right[block]
        candidates=centres[:,None]+delta[:,None]*lateral_range[None,:,None]
        flat=candidates.reshape(-1,3)
        idx=np.repeat(block,len(lateral_range))
        valid=covered(mesh,flat,along[idx],right[idx])
        subset=np.flatnonzero(valid)
        if not len(subset):return
        valid[subset]=paint_bound(streets,meta,flat[subset],p,idx[subset])>=HALF+.62
        matrix=valid.reshape(len(block),-1)
        if not matrix.any(1).all():return
        common=np.flatnonzero(matrix.all(0))
        if len(common):
            k=common[0]
            if k+2 in common:k+=2
            shift[block]=lateral_range[k]
        else:
            positive=np.tile(lateral_range>0,(len(block),1))
            candidates=[]
            for side in (positive,~positive):
                keep=side&matrix
                if not keep.any(1).all():continue
                k=keep.argmax(1)
                candidates.append(lateral_range[k])
            if not candidates:return
            shift[block]=min(candidates,key=lambda x:np.linalg.norm(x))
    extent=float(np.max(abs(shift)))
    for radius,blur in ((4.8,2.4),(3.3,1.7),(2.3,1.35),(7.,3.2)):
        # Round the displacement vector rather than the lane itself. Do not
        # introduce an instantaneous lateral jump at either side of the gap.
        width=1+2*int(radius/t[1])
        d=maximum_filter1d(np.maximum(0.,shift),width)-maximum_filter1d(np.maximum(0.,-shift),width)
        move=gaussian_filter1d(d[:,None]*right,blur/t[1],axis=0)
        fade=np.clip((np.minimum(t,ride.total-t)-1.)/max(2.,2.*extent),0.,1.)
        q=p+move*(fade**2*(3.-2.*fade))[:,None]
        if np.max(np.linalg.norm(np.diff(q[:,:2],axis=0),axis=1))>t[1]*1.42:continue
        yield Arc(q),dict(height=scale(np.max(abs(dz))),offset=scale(extent),radius=radius,sigma=blur)

def repair(network,path,ride,meta,before):
    if any(before[k]for k in ('graphOverlap','axisOverlap','outerCross','missingOuter')):return
    if not 0.<before['unsupported']<88.:return
    tic=time.perf_counter()
    for guess,info in alternatives(network,ride,meta):
        good=shape(network,guess,meta)
        if not passes(good)or good['minimum']<.45:continue
        if good['wobble']>max(12.,before['wobble']+.5)or good['turns']['maxDeg']>before['turns']['maxDeg']+3:continue
        p,a,r,_=basis(guess,.305)
        if not covered(network.mesh,p,a,r).all():continue
        if volumes().blocked(guess.p,width=.49,top=1.79):continue
        progress=0.
        for point in meta['goal'][:-1]:
            d,s,_=guess.project(point,near=progress,back=0.,ahead=guess.total)
            if d>1.55 or s-progress<2. or abs(guess.at(s)[2]-point[2])>.95:break
            progress=s
        else:
            if max(np.linalg.norm(np.array(guess.p[i])-ride.p[i]) for i in (0,-1))>.001:continue
            info.update(previous=before,seconds=scale(time.perf_counter()-tic))
            meta.update(correction=info,estimate=scale(meta['estimate']+(guess.total-ride.total)/6.))
            path['legs'][1].update(path=guess.p,length=guess.total)
            return path,guess,meta
