"""Count independent non-ground map instances on bearings withheld from the fit."""
from Field import *
from Field.sa_geometry import level,indices

def unused(sw):
    used=set(indices(sw))|set(indices(sw,phase=.5))
    return sorted(set(range(len(sw.original[0])))-used)

def evidence(scene,sw,pose,w=608):
    ids=unused(sw)
    if len(ids)<5:return {}
    if len(ids)>12:ids=[ids[i]for i in np.rint(np.linspace(0,len(ids)-1,12)).astype(int)]
    eye=np.asarray(pose['eye'],'d')
    check,parts=level(scene,sw,eye,pose['heading'],pose['pitch'],ids,w)
    if not check or not check['accepted']:return {}
    p,d,right,ix=map(np.concatenate,zip(*parts))
    dist=np.linalg.norm(p,axis=1)
    v=p/dist[:,None]
    error=np.linalg.norm(np.cross(v,d),axis=1)*201.
    # Require surfaces above the immediate floor and at least 3.5 m from the camera.
    origin=np.broadcast_to(eye,v.shape)
    _,depth,obj=scene.trace(origin,v)
    stable=(dist>=3.5)&(p[:,2]>-.86)&(obj>=0)&(abs(depth-dist)<np.maximum(.05,.007*dist))
    # Repeated image measurements of the same volume must not count as new landmarks.
    # Retain one bearing per point voxel, allow several angles to support a single object.
    ok=stable&(error<1.38)
    far=stable&(dist>=17.)
    def ratio(mask):
        return scale((ok&mask).sum()/max(1,mask.sum()))
    model_count=np.bincount(scene.model)
    tags=np.flatnonzero(ok)
    if not len(tags):return {}
    bucket=np.floor(p[tags]/.45).astype('i')
    _,j=np.unique(np.c_[obj[tags],bucket],axis=0,return_index=True)
    physical=tags[j]
    keys,num=np.unique(obj[physical],return_counts=True)
    # No single tree, long fence or large facade can dominate the decision.
    counts=np.bincount(obj[stable],minlength=len(scene.model))
    precise=np.bincount(obj[ok],minlength=len(scene.model))
    keep=(num>=5)&(precise[keys]>=.73*counts[keys])
    kept=keys[keep]
    active=physical[np.isin(obj[physical],kept)]
    rays=v[active]
    angles=np.arctan2(rays[:,1],rays[:,0])-pose['heading']
    sectors=np.rint(angles*6./math.pi).astype('i')%12
    azimuth=np.bincount(sectors,minlength=12)
    visible=scene.model[kept]
    far_count=int(np.sum(far[active]))
    rare=np.unique(visible[model_count[visible]<=24])
    return dict(check=check,frames=len(ids),instances=len(kept),models=len(np.unique(visible)),rare=len(rare),
        ratio=ratio(stable),farRatio=ratio(far),count=len(active),far=far_count,
        capped=int(np.minimum(num[keep],15).sum()),spread=int((azimuth>=5).sum()),
        views=len(np.unique(ix[active])),median=scale(np.median(error[active]))if len(active)else None)

def qualifies(a):
    if not a:return False
    q=a['check']
    if (q['views']<5 or q['inliers']<1450 or q['sectors']<7 or q['residual']>.39 or
        np.linalg.norm(q['shift'][:3])>.012 or abs(q['shift'][3])>.004 or abs(q['shift'][4])>.004):return False
    if not (a['views']>=6 and a['instances']>=4 and a['models']>=4 and a['spread']>=4 and
            a['count']>=90 and a['far']>=30 and a['capped']>=45 and a['median']<=.59):return False
    # When the aggregate fit is weaker, demand broad support from many different objects.
    if q['ratio']>=.95:return a['ratio']>=.80 and a['farRatio']>=.70
    return (q['ratio']>=.90 and a['ratio']>=.87 and a['farRatio']>=.80 and
            a['models']>=7 and a['spread']>=7 and a['capped']>=80)

def verify(scene,sw,out):
    if out.get('accept')or out.get('collision'):return
    pose=out['test']
    if not pose.get('accepted'):return
    fit=pose['checks'][-1]
    if not fit or fit['ratio']<.79 or fit['residual']>.49 or fit['views']<4 or fit['inliers']<950:return
    from Field.sa_separation import clear_body,competition
    if not clear_body(out):return
    a=evidence(scene,sw,pose)
    out['objects']=a
    if not qualifies(a):return
    cmp=out.get('translations')or competition(scene,sw,pose)
    out['translations']=cmp
    delta=cmp['difference']
    if cmp['rank']!=1 or cmp['count']<36 or min(delta[0],delta[2],delta[3])<.060:return
    if not out.get('hold') and (a['models']<7 or a['spread']<7 or min(delta[0],delta[2],delta[3])<.095):return
    # This independent test is the final quality measurement. It does not update the pose.
    pose['checks'].append(a['check'])
    out.update(accept=True,distinct='multiple objects on withheld bearings')
