"""Independent multiview test on raw Android observations. No motion is authorized by this replay."""
from Field import *
from Field.sa_geometry import level
from Field.sa_client import credible,consensus,clip_pose
from Field.sa_separation import clear_body
from Field.sa_twins import twins
from Field.sa_structures import stable,corroborate
from concurrent.futures import ThreadPoolExecutor

def bearings(angles):
    # Reserve the middle of the observed arc for checking. Nearly identical
    # images stay on the same side of the split.
    a=np.unwrap(angles)
    lo=int(a.argmin());hi=int(a.argmax())
    inner=np.arange(len(a))
    margin=math.radians(11.)
    choices=inner[(a>a[lo]+margin)&(a<a[hi]-margin)]
    if not len(choices):return []
    centre=choices[np.argmin(abs(a[choices]-.5*(a[lo]+a[hi])))]
    fit=[lo,hi]
    while len(fit)<4:
        nearest=np.min(abs(a[:,None]-a[fit+[centre]]),axis=1)
        if nearest.max()<margin:break
        fit.append(int(nearest.argmax()))
    return sorted(fit)

def approach(scene,sw,row):
    eye=row[:3].astype('d')
    h=angle(row[3]);q=sw.pitch
    a=sw.angles
    ids=bearings(a)
    if len(ids)<2:return
    checks=[]
    for w in (192,288,400,480):
        check,_=level(scene,sw,eye,h,q,ids,w,robust=w<300)
        if not check or check['views']<2 or check['inliers']<24 or check['ratio']<.10:return
        checks.append(check)
        delta=np.array(check['shift'])
        if np.linalg.norm(delta[:3])>1.45 or abs(delta[2])>.37 or abs(delta[3])>.116 or abs(delta[4])>.078:return
        eye+=delta[:3];h=angle(h+delta[3]);q+=delta[4]
    return dict(eye=eye.tolist(),az=h,pitch=q,checks=checks,fit=list(map(int,ids)))

def validate(scene,sw,raw,pose):
    r=pose['checks'][-1]
    wide=r['residual']>.70
    if not r['accepted']or r['ratio']<.48 or r['inliers']<170:return
    if wide and (r['residual']>1.0 or r['ratio']<.62 or r['inliers']<750):return
    if not clear_body(dict(test=pose)):return
    eye=pose['eye'];h=pose['az']
    def each(j,alternative=None):
        az=h+sw.angles[j]
        pixels=raw[j]
        if alternative is not None:
            pixels,offset=alternative
            az+=offset
        pitch=pose['pitch']+float(sw.pitchByFrame[j])-sw.pitch
        trial=clip_pose(scene,pixels,eye,az,pitch,focal=sw.focal640)
        error=scale(math.dist(trial['eye'],eye))
        turn=scale(math.degrees(abs(angle(trial['az']-az))))
        usable=credible(trial)and error<.19 and turn<1.6
        separate=min(abs(angle(sw.angles[j]-sw.angles[k]))for k in pose['fit'])>=math.radians(11.)
        return dict(frame=j,az=trial['az'],eye=trial['eye'],error=error,headingShift=turn,usable=usable,heldout=separate,
                    initial=j in pose['fit'],stable=stable(trial)and error<.10 and turn<1.,
                    check=trial['trace'][-1]if trial['trace']else None)
    with ThreadPoolExecutor(max_workers=3)as workers:probes=list(workers.map(each,range(len(raw))))
    good=[r for r in probes if r['usable']]
    result=consensus(good,heldout=True)
    if wide and (not result or len(result['frames'])<4 or result['diameter']>.11):result=None
    # Require at least one successful view outside the bearings used for the central fit.
    if result and not any(not r['initial']and r['frame']in result['frames']for r in good):result=None
    if not result:result=corroborate(scene,sw,pose,probes,wide)
    bracket=getattr(sw,'bracket',None)
    if not result and bracket and not probes[0]['usable']and np.array_equal(raw[0],bracket[0]):
        # A sharper exposure may rescue an endpoint. It never counts as a
        # new independent bearing or a second vote from the same direction.
        _,extra,note=bracket
        alt=each(0,(extra,note['offset']))
        alt.update(heldout=False,initial=True,source=note['replacement'])
        pose['exposure']=alt
        if alt['usable']:
            test=consensus([alt,*good],heldout=True)
            if test and 0 in test['frames']and (not wide or (len(test['frames'])>=4 and test['diameter']<=.11)):
                result=dict(test,verification='same bearing, later exposure',replacement=note['replacement'])
    pose.update(probes=probes,agreement=result)
    return result

def seek(scene,sw,raw,leaders,budget=2.3):
    start=time.perf_counter()
    attempts=[];count=0;fix=None
    for i,row in enumerate(leaders[:20]):
        if time.perf_counter()-start>budget-.38:break
        count+=1
        pose=approach(scene,sw,row)
        if not pose:continue
        if any(xy(pose['eye'],p['eye'])<.13 and abs(angle(p['az']-pose['az']))<.009 for p in attempts):continue
        pose.update(rank=i+1)
        attempts.append(pose)
        test=validate(scene,sw,raw,pose)
        if not test:continue
        # A repeated neighbourhood requires a separate, discriminative object test.
        others=twins().infer(pose['eye'],pose['az'])
        if others:
            pose['otherDistricts']=len(others)
            continue
        fix=test;break
    return dict(accepted=bool(fix),fix=fix,attempts=attempts,seen=count,elapsed=scale(time.perf_counter()-start))
