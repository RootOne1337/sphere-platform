"""Calibrate the angular field from images with an independent, broad range of lens parameters.
No route, synthetic pitch, assumed focal length, bearing hints or EXIF are used to estimate the result.
"""
from Field import *
from Field.anchors import features,gray,candidates
from Field.source_sweep import extract,captures
from Field.sa_sweep import packet,NATIVE
from scipy.optimize import least_squares
from concurrent.futures import ThreadPoolExecutor
import cv2

def points(frame):
    small=cv2.resize(frame,(640,360),interpolation=cv2.INTER_AREA)
    return features(gray(small))

def pairs(frames):
    with ThreadPoolExecutor(max_workers=2)as pool:keys=list(pool.map(points,frames))
    rows=[]
    for j in range(len(keys)):
        for b in (1,2):
            k=(j+b)%len(keys)
            hit=candidates(keys[j],keys[k])
            if not hit:continue
            u,v=hit
            moving=(np.abs(v[:,0]-u[:,0])>12)
            u,v=u[moving],v[moving]
            if len(u)<16:continue
            _,mask=cv2.findHomography(u,v,cv2.USAC_MAGSAC,2.4,maxIters=1000,confidence=.995)
            if mask is None:continue
            use=mask.ravel()==1
            if use.sum()<13:continue
            x=u[use]-[319.5,179.5];y=v[use]-[319.5,179.5]
            if min(np.ptp(x[:,0]),np.ptp(x[:,1]))<57:continue
            rows.append((x,y))
    if len(rows)<5:raise ValueError('Too few independent view overlaps')
    return rows

def fit_lens(pairs,free_center=False):
    # For pure yaw the altitude is shared and the angle difference is constant per pair.
    u=np.vstack([q[0]for q in pairs]);v=np.vstack([q[1]for q in pairs])
    ix=np.repeat(np.arange(len(pairs)),[len(q[0])for q in pairs])
    n=np.bincount(ix)
    even=np.arange(len(ix))%2==0
    def rays(xy,f,p):
        w,h=xy.T
        z=f*math.cos(p)+h*math.sin(p)
        return np.arctan2(w,z),np.arctan2(f*math.sin(p)-h*math.cos(p),np.hypot(w,z))
    def residual(parameters,query):
        f=math.exp(parameters[0]);p=parameters[1]
        offset=parameters[2:]if free_center else 0.
        a,c=rays(u-offset,f,p);b,d=rays(v-offset,f,p)
        diff=(b-a)*f
        # Derive per-link yaw on the training half only. Evaluate it on the remaining matches.
        ref=np.bincount(ix[even],weights=diff[even],minlength=len(n))/np.bincount(ix[even],minlength=len(n)).clip(1)
        return np.column_stack((diff-ref[ix],(c-d)*f))[query]
    tries=[]
    for f0 in (151.,385.,683.):
        initial=[math.log(f0),0.];low=[math.log(115.),-.80];high=[math.log(850.),.42]
        if free_center:
            initial.extend([0.,0.]);low.extend([-35.,-40.]);high.extend([35.,40.])
        fit=least_squares(lambda p:residual(p,even).ravel(),np.array(initial),
              bounds=(low,high),loss='soft_l1',f_scale=1.35,max_nfev=40)
        tries.append((fit.cost,fit.x))
    x=min(tries,key=lambda t:t[0])[1]
    measured=math.exp(x[0]);test=np.linalg.norm(residual(x,~even),axis=1)
    off=x[2:] if free_center else np.zeros(2)
    return dict(principalOffset640=off.round(4).tolist(),axisAtFrameCentreDeg=scale(math.degrees(x[1]+math.atan(off[1]/measured))),
                pairs=len(n),matches=len(u),focal640=scale(measured),
                horizontalDeg=scale(math.degrees(2*math.atan(320./measured))),pitchDeg=scale(math.degrees(x[1])),
                residualHeldOutPx=stats(test),testMatches=len(test),
                startsFocal=[scale(math.exp(r[1][0]))for r in tries])

def archive_frames(row):
    idx=int(row['id'][1:])
    source=captures()[idx]
    if digest(source)!=row['sha256']:raise ValueError('Different source')
    times={q['i']:q['t']for q in read(RUNS/f'archive-{idx:02d}.json')['selectedFrames']}
    frames=extract(source,{i:times[i]for i in row['frames']})
    return [frames[i]for i in row['frames']]

def check(name):
    if name.startswith('bundle'):
        meta=read(RUNS/f'{name}.json')
        images=archive_frames(meta);origin=meta['sha256']
    else:
        images,_=packet(name);origin=digest(NATIVE/f'{name}-ring.npz')
    matches=pairs(images)
    r=fit_lens(matches)
    r['adjusted']=fit_lens(matches,True)
    print(name,r['horizontalDeg'],r['pitchDeg'],r['matches'],r['residualHeldOutPx']['p50'],r['startsFocal'],flush=True)
    return dict(id=name,source=origin,**r)

def report(names,key):
    results=[]
    for name in names:
        try:results.append(check(name))
        except ValueError as ex:print(name,str(ex),flush=True);results.append(dict(id=name,error=str(ex)))
    save(key,dict(results=results,scope='FOV fitted independently from rotational correspondences. Three source clips in five overlapping windows, no server coordinates or APK setting inferred. Angular bounds apply to these clips only.'))
    return results

if __name__=='__main__':
    labels=[p.stem for p in sorted(RUNS.glob('bundle-*.json'))]
    report(labels+['yard','town','central','north','rural'],'sa-lens')
