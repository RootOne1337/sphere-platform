"""Remove oscillation at pairs of closely spaced bends. Verify the complete swept footprint."""
from Field import *
from Field.arc import Arc
from Field.sa_solids import volumes
from Field.sa_clearance import shape,passes
from scipy.ndimage import gaussian_filter1d

def soften(arc,size=3.5,lateral=.9):
    if not .2<=size<=6 or not .1<=lateral<=2.1:raise ValueError('Smoothing range')
    xyz=np.array(arc.samples(.35))
    s=np.linspace(0,arc.total,len(xyz))
    shift=gaussian_filter1d(xyz,size/s[1],axis=0,mode='nearest')-xyz
    taper=np.clip(np.minimum(s-6.,arc.total-s-6.)/4.,0.,1.)
    # Lateral is a soft scale. Low-pass the weight too, to avoid a new kink at the transition.
    blend=np.minimum(1.,lateral/np.maximum(np.linalg.norm(shift[:,:2],axis=1),1.e-7))
    smooth=xyz+shift*(taper*gaussian_filter1d(blend,1.7/s[1]))[:,None]
    return Arc(smooth)

def checked(streets,line,meta,via):
    tic=time.perf_counter()
    before=meta['clearance']
    if not passes(before):raise ValueError('Initial lane invalid')
    for radius,drift in ((3.5,.9),(2.6,.6)):
        proposal=soften(line,radius,drift)
        old=np.asarray(line.samples(.35))
        if len(proposal.p)!=len(old):continue
        peak=float(np.linalg.norm(np.asarray(proposal.p)[:,:2]-old[:,:2],axis=1).max())
        if peak>1.3:continue
        if volumes().blocked(proposal.p,width=.49,bottom=.18):continue
        matched=[];last=0.
        for point in via:
            d,u,offset=proposal.project(point,near=last,back=0.,ahead=proposal.total)
            if d>1.55 or u-last<2. or abs(point[2]-proposal.at(u)[2])>.95:break
            last=u;matched.append(u)
        if len(matched)!=len(via):continue
        audit=shape(streets,proposal,meta)
        if not passes(audit)or audit['minimum']<.45:continue
        if audit['turns']['maxDeg']>before['turns']['maxDeg']:continue
        meta.update(originalClearance=before,clearance=audit,smoothing=dict(radius=radius,lateralScale=drift,
                 seconds=scale(time.perf_counter()-tic),checks=matched,originalLength=scale(line.total),maxShift=scale(peak)))
        return proposal
    meta['smoothing']=dict(radius=0.,seconds=scale(time.perf_counter()-tic))
    return line
