"""Reduce steering demand without smoothing a wheel off a real surface."""
import numpy as np
from scipy.ndimage import gaussian_filter1d,maximum_filter1d
from Field import scale,time
from Field.arc import Arc
from Field.sa_checks import samples
from Field.sa_clearance import shape,passes
from Field.sa_solids import volumes
from Field.sa_lineclear import covered,basis

def proposal(line,mesh,radius):
    # Work in metres. Restore the original elevations on a slope or bridge.
    # A poor surface at one junction must not veto an unrelated bend.
    p,_,s=samples(line,.295,1.6)
    sigma=radius/s[1]
    move=np.zeros_like(p)
    move[:,:2]=gaussian_filter1d(p[:,:2],sigma,axis=0,mode='nearest')-p[:,:2]
    amp=np.linalg.norm(move[:,:2],axis=1)
    g=np.minimum(1.,.83/np.maximum(amp,.0001))
    fade=np.clip((np.minimum(s,line.total-s)-5.)/5.,0.,1.)
    move*=((fade*fade*(3.-2.*fade))*gaussian_filter1d(g,2./s[1]))[:,None]
    limited=0
    for cycle in range(3):
        q=p+move
        if np.max(np.linalg.norm(move,axis=1))>1.3:break
        test=Arc(q)
        if len(test.s)!=len(q):break
        x,front,right,t=basis(test,.295)
        missing=np.flatnonzero(~covered(mesh,x,front,right))
        if not len(missing):
            peak=float(np.linalg.norm(move,axis=1).max())
            yield test,dict(maxShift=scale(peak),surfaceLimits=limited,iterations=cycle+1)
            break
        # The local taper also covers both overhangs. Each trial is checked
        # again at its own headings and positions before use.
        problem=np.zeros(len(q))
        j=np.searchsorted(test.s,t[missing]).clip(0,len(q)-1)
        problem[j]=1.
        limited+=len(j)
        factor=gaussian_filter1d(maximum_filter1d(problem,1+2*int(4.6/s[1])),1.45/s[1])
        move*=np.maximum(0.,1.-1.16*factor)[:,None]

def validate(streets,line,meta,via):
    if volumes().blocked(line.p,width=.49,bottom=.18,top=1.79):return
    matches=[]
    for point in via:
        last=matches[-1] if matches else 0.
        d,u,_=line.project(point,near=last,back=0.,ahead=line.total)
        if d>1.55 or u-last<2. or abs(point[2]-line.at(u)[2])>.95:return
        matches.append(u)
    audit=shape(streets,line,meta)
    if not passes(audit) or audit['minimum']<.45:return
    return audit,matches

def checked(streets,line,meta,via):
    start=time.perf_counter()
    before=meta['clearance']
    if not passes(before):raise ValueError('Unsafe source proposal')
    # A lower peak alone is insufficient if one four-metre bend becomes sharper.
    for radius in (2.12,1.35):
        for test,info in proposal(line,streets.mesh,radius):
            if any(np.linalg.norm(np.array(test.p[j])-line.p[j])>.001 for j in (0,-1)):continue
            result=validate(streets,test,meta,via)
            if result is None:continue
            audit,matches=result
            if audit['wobble']>=before['wobble']-.25:continue
            if audit['turns']['maxDeg']>before['turns']['maxDeg']:continue
            info.update(radius=radius,seconds=scale(time.perf_counter()-start),checks=matches,
                        originalLength=scale(line.total),method='local')
            meta.update(originalClearance=before,clearance=audit,smoothing=info)
            return test
    meta['smoothing']=dict(radius=0.,method='local',seconds=scale(time.perf_counter()-start))
    return line

def fallback(streets,line,meta,via):
    from Field.sa_smooth import checked as standard
    tick=time.perf_counter()
    first=standard(streets,line,meta,via)
    if meta['smoothing']['radius']:return first
    second=checked(streets,line,meta,via)
    meta['smoothing'].update(seconds=scale(time.perf_counter()-tick),fallback=True)
    return second
