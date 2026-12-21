"""Match ordered waypoints to separate visits on a path or a sampled ride.

A later closer pass cannot steal an earlier waypoint. Each contiguous approach to
a single target contributes its nearest sample, with height checked before ranking.
"""
import numpy as np
from Field import scale


def candidate_runs(mask,errors):
    valid=np.flatnonzero(mask)
    if not len(valid):return []
    ends=np.r_[0,np.flatnonzero(np.diff(valid)>1)+1,len(valid)]
    return [int(valid[a+np.argmin(errors[valid[a:b]])])for a,b in zip(ends,ends[1:])]


def sequence(groups,start=0.,gap=2.):
    # For each possible arrival keep the least total error among all allowed
    # prefixes. Forward stations make a single pass through the predecessors enough.
    current=[(float(start),0.,[])]
    for choices in groups:
        active=[]
        index=0
        best=None
        for s,d,tag in choices:
            while index<len(current) and s-current[index][0]>=gap:
                row=current[index]
                if best is None or row[1]<best[1]:best=row
                index+=1
            if best is not None:active.append((s,best[1]+d*d,best[2]+[tag]))
        if not active:break
        current=active
    return min(current,key=lambda x:(x[1],x[0]))[2]


def fit(line,marks,*,radius=1.55,start=0.,end=None):
    if not len(marks):return []
    if not np.isfinite(marks).all()or np.asarray(marks).shape!=(len(marks),3):raise ValueError('Waypoint coordinates')
    p=np.asarray(line.p,'d');s=np.asarray(line.s,'d')
    u=np.diff(p,axis=0)
    lengths=np.diff(s)
    if np.any(lengths<=0.):raise ValueError('Degenerate path')
    unit=u/lengths[:,None]
    groups=[]
    for goal in marks:
        rel=np.asarray(goal)-p[:-1]
        along=np.clip(np.einsum('ij,ij->i',rel[:,:2],unit[:,:2]),0.,lengths)
        delta=rel-along[:,None]*unit
        d=np.hypot(delta[:,0],delta[:,1])
        at=s[:-1]+along
        valid=(d<=radius)&(np.abs(delta[:,2])<=.95)
        # When adjacent long segments traverse the target twice, separate their
        # projections if the intermediate vertex leaves the acceptance circle.
        ids=np.flatnonzero(valid)
        if not len(ids):return
        join=np.hypot(rel[ids[1:],0],rel[ids[1:],1])<=radius
        join&=abs(rel[ids[1:],2])<=.95
        cuts=np.r_[0,np.flatnonzero((np.diff(ids)>1)|~join)+1,len(ids)]
        choices=[]
        for a,b in zip(cuts,cuts[1:]):
            j=ids[a+np.argmin(d[ids[a:b]])]
            if end is None or at[j]<=end:choices.append((float(at[j]),float(d[j]),float(at[j])))
        groups.append(choices)
    chain=sequence(groups,start)
    return chain if len(chain)==len(marks)else None


def visits(riding,marks):
    # Post-drive only. The physical recorder reports a seated skeleton origin
    # around 1.1 m above the road, whereas requested Z denotes the road surface.
    if not len(marks)or not len(riding):return []
    p=riding[:,2:5]
    s=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1))]
    groups=[]
    for goal in marks:
        delta=p-goal
        d=np.hypot(delta[:,0],delta[:,1])
        mask=(d<=2.1)&(abs(delta[:,2]-1.1)<=.85)
        chosen=candidate_runs(mask,d)
        groups.append([(s[j],d[j],dict(point=goal,distance=scale(d[j]),second=scale(riding[j,0]),
                       heightAbove=scale(delta[j,2]),travel=scale(s[j])))for j in chosen])
    return sequence(groups,start=-2.)
