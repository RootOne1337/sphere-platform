"""Audit an observed pedestrian trajectory against a separate static surface and floor map.
The controller does not import this module. The avatar's centreline and the lateral margins are separate.
"""
from Field.walknet import walking_mesh,pavement,continuous_floor
from Field.gait import ground
from Field import *
from map_view import sc
from collections import Counter
import re
from Field.arc import Arc

def type_at(p):
    z=p.get('floor')
    if z is None or abs(z-p['referenceZ'])>.40 or p['water']is not None and p['water']>z-.05:
        return 'unsupported'
    def same(k):return p.get(k)is not None and abs(z-p[k])<.40
    foot,pad,road=same('footpath'),same('paving'),same('road')
    if road and (foot or pad):return 'overlap'
    if road:return 'road'
    if foot:return 'footpath'
    if pad:return 'paving'
    return 'other'

def support(points):
    tiles=np.floor(points[:,0,:2]/192).astype(int)
    heights=np.full(points.shape[:2],np.nan)
    for i,j in np.unique(tiles,axis=0):
        indices=np.flatnonzero((tiles[:,0]==i)&(tiles[:,1]==j));x=i*192;y=j*192
        scene=sc.Scene((x-1,x+193,y-1,y+193),REV,texture_limit=96)
        z,valid=ground(scene,points[indices].reshape(-1,3))
        heights[indices]=np.where(valid,z,np.nan).reshape(-1,3)
        del scene
    return heights

def profile(surface,path,track):
    result=[];bodies=0
    for a,b in zip(path,path[1:]):
        row=surface._measure(a.tolist(),b.tolist(),samples=5)
        kinds={type_at(i)for i in row['profile']}
        if row['bodyIntersections']:bodies+=1
        kind=next((k for k in ('road','unsupported','overlap','other','paving','footpath')if k in kinds),'unsupported')
        result.append(kind)
    ds=np.diff(track);count=Counter(result)
    lengths={k:scale(ds[np.array(result)==k].sum())for k in sorted(count)}
    for k in ('footpath','paving','road','other','unsupported','overlap'):lengths.setdefault(k,0.)
    lengths.update(confirmed=scale(lengths['footpath']+lengths['paving']))
    ids=np.flatnonzero(np.array(result)=='road')
    adverse=np.flatnonzero(np.isin(result,['other','unsupported','overlap']))
    return dict(metres=lengths,segments=count,blocked=bodies,roadSamples=np.around(track[ids[:8]],2).tolist(),
                uncertainSamples=np.around(track[adverse[:8]],2).tolist())

def check(surface,samples,*,spacing=.34,margin=.21):
    # The avatar has a vertical origin near the hips. Cast down at centre and both sides.
    pos=np.array(samples[:,2:5],copy=True)
    pos[:,2]-=.91
    side=np.c_[np.sin(samples[:,8]),-np.cos(samples[:,8]),np.zeros(len(pos))]
    points=np.stack((pos,pos-margin*side,pos+margin*side),axis=1)
    heights=support(points)
    d=np.r_[0,np.cumsum(np.linalg.norm(np.diff(pos[:,:2],axis=0),axis=1))]
    jump=abs(np.diff(heights[:,0],prepend=heights[0,0]))
    gaps=(~np.isfinite(heights)).any(1)|(jump>.34)
    if d[-1]<.3:raise ValueError('Too little observed movement')
    corrected=np.where(np.isfinite(heights),heights,points[:,:,2])
    points[:,:,2]=corrected
    track=np.linspace(0,d[-1],1+math.ceil(d[-1]/spacing))
    def audit(i):
        p=np.stack([np.interp(track,d,axis)for axis in points[:,i].T],1)
        return profile(surface,p,track)
    return dict(metres=scale(d[-1]),samples=len(samples),spacing=spacing,halfWidth=margin,rays=heights.size,
            missing=int(np.isnan(heights).sum()),gapLength=scale(np.diff(d,prepend=0.)[gaps].sum()),
            highSteps=int((jump>.34).sum()),heightJump=stats(jump[np.isfinite(jump)]),
            centre=audit(0),left=audit(1),right=audit(2))

def grade(names):
    with walking_mesh()as nav,pavement(nav)as surface:
        for name in names:
            if not re.fullmatch('[a-z0-9-]+',name):raise ValueError(name)
            f=CACHE/f'sa/{name}.json'
            data=read(f);s=np.asarray([u for u in data['skeleton']if u[0]>=0])
            if s[:,11].any():raise ValueError('Driving segment present')
            row=check(surface,s)
            row.update(trace=digest(f),id=name,scope='Centreline and 21 cm margins. Static floor and materials, no assertion about Android. Intervals are classified conservatively by the weakest sample.')
            save('sa-floor-'+name,row)
            print(name,row['metres'],row['missing'],row['gapLength'],row['centre']['metres'],row['centre']['blocked'],flush=True)
if __name__=='__main__':grade(sys.argv[1:])
