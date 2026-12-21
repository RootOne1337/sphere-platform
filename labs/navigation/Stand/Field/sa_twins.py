"""Discover competing poses from repeated constellations of static map models.

Only map model placements and a visually proposed pose are used to enumerate alternatives.
A vote is per independent model family, regardless of instance count or texture size.
"""
from Field import *
from Field.sa_instance import scene_db
from contextlib import closing
from collections import defaultdict
from functools import lru_cache
from scipy.spatial.transform import Rotation
from scipy.spatial import cKDTree

class Districts:
    def __init__(self):
        sql="""select i.model,i.x,i.y,i.z,i.qx,i.qy,i.qz,i.qw,
                s.minx,s.maxx,s.miny,s.maxy from instance i join spatial s on s.id=i.id
                order by i.model,i.id"""
        with closing(scene_db())as db:raw=np.array(db.execute(sql).fetchall())
        model=raw[:,0].astype(int)
        counts=np.bincount(model)[model]
        size=raw[:,[9,11]]-raw[:,[8,10]]
        large=(size.prod(1)>12.)&(size.max(1)>5.)
        keep=(counts>1)&(counts<=120)&large
        raw=raw[keep]
        self.keys=model[keep]
        self.centre=raw[:,1:4].copy()
        self.frame=Rotation.from_quat(raw[:,4:8]).as_matrix()
        self.lo=raw[:,[8,10]]
        self.hi=raw[:,[9,11]]
        self.radius=.5*np.linalg.norm(self.hi-self.lo,axis=1)
        self.trees=[]
        prev=-1.
        for r in (12.,32.,80.,180.,512.,4096.):
            ids=np.flatnonzero((self.radius>prev)&(self.radius<=r))
            if len(ids):self.trees.append((r,ids,cKDTree(((self.lo+self.hi)*.5)[ids])))
            prev=r
        self.n=counts[keep]
        self.first=np.searchsorted(self.keys,self.keys)
    def near(self,eye,span=32.):
        xy=np.array(eye[:2])
        ids=np.concatenate([idx[tree.query_ball_point(xy,span+radius)]for radius,idx,tree in self.trees])
        if not len(ids):return ids
        delta=np.maximum(0.,np.maximum(self.lo[ids]-xy,xy-self.hi[ids]))
        return ids[(np.linalg.norm(delta,axis=1)<=span)&(abs(self.centre[ids,2]-eye[2])<36.)]
    def infer(self,eye,heading,span=32.):
        active=self.near(eye,span)
        if not len(active):return []
        count=self.n[active]
        i=np.repeat(active,count)
        j=self.first[i]+np.arange(len(i))-np.repeat(count.cumsum()-count,count)
        mat=self.frame[j]@self.frame[i].transpose(0,2,1)
        point=self.centre[j]+np.einsum('ijk,ik->ij',mat,np.asarray(eye)-self.centre[i])
        use=(j!=i)&(mat[:,2,2]>.9999)&(np.linalg.norm(point[:,:2]-eye[:2],axis=1)>2.35)
        opts=np.flatnonzero(use)
        if not len(opts):return []
        yaw=np.arctan2(mat[:,1,0],mat[:,0,0])
        x=np.column_stack([point[opts],np.sin(yaw[opts])*45.,np.cos(yaw[opts])*45.])
        neighbours=cKDTree(x).query_ball_tree(cKDTree(x),.46)
        removed=set();results=[]
        for a,b in sorted(enumerate(neighbours),key=lambda q:-len(q[1])):
            if len(b)<2:break
            if a in removed:continue
            k=opts[b]
            keys=np.unique(self.keys[i[k]])
            if len(keys)<2:continue
            evidence=np.r_[self.radius[i[k]]]
            if len(keys)==2 and max(evidence)<16.:continue
            pos=np.median(point[k],axis=0)
            q=math.atan2(np.sin(yaw[k]).sum(),np.cos(yaw[k]).sum())
            removed.update(b)
            if any(xy(pos,r['eye'])<1.6 and abs(angle(heading+q-r['heading']))<.03 for r in results):continue
            results.append(dict(eye=pos.tolist(),heading=angle(heading+q),models=len(keys),support=len(set(i[k])),
                          largest=scale(max(evidence)),distance=scale(xy(eye,pos))))
        return sorted(results,key=lambda r:(-r['models'],-r['support'],-r['largest']))

@lru_cache(maxsize=1)
def twins():return Districts()

from Field.sa_axiscast import observed,directions,order_set
from scipy.ndimage import gaussian_filter,maximum_filter

def sample(scene,pose,lat,w):
    rays=directions(np.arange(w)*math.tau/w+pose['heading'],lat)
    rays=np.ascontiguousarray(rays.reshape(-1,3),'f')
    origin=np.broadcast_to(np.array(pose['eye'],'f'),rays.shape)
    image,depth,objects=scene.trace(origin,rays)
    shape=(len(lat),w)
    models=scene.model[objects]
    models[objects<0]=-1
    return (image.reshape(*shape,3),depth.reshape(shape),models.reshape(shape))

def structure(image):
    a=image@np.array([.30,.55,.15],'f')
    def avg(v,k):return gaussian_filter(v,(k,k),mode=('nearest','wrap'))
    small=avg(a,.66)
    y,x=np.gradient(small)
    strength=np.hypot(y,x)
    hp=small-avg(a,2.4)
    d=np.sqrt(strength**2+3.**2)
    return np.stack((x/d,y/d,hp/np.sqrt(hp**2+3.**2)),axis=2),strength

def comparison(scene,sw,first,second,w=576):
    lat=np.linspace(.225,-.395,1+int(.62*w/math.tau),dtype='f')
    a,da,ma=sample(scene,first,lat,w)
    b,db,mb=sample(scene,second,lat,w)
    d1=np.where(da>0.,da,170.)
    d2=np.where(db>0.,db,170.)
    # Do not let the texture of repeated geometry vote twice. Samples around dissimilar
    # depths and objects are compared symmetrically at the two hypothesised locations.
    distinct=((abs(d1-d2)>np.maximum(1.,np.minimum(d1,d2)*.08))|(ma!=mb))&(np.minimum(d1,d2)<148.)
    field=maximum_filter(distinct,(3,3),mode=('nearest','wrap'))
    q=observed(sw,w,lat)
    u,c1=structure(a);v,c2=structure(b);t,show=structure(q)
    base=np.minimum(1.,show/3.)*np.minimum(1.,np.maximum(c1,c2)/3.)*field
    product=(u-v)*t
    support=np.sqrt(((u-v)**2).sum(2))
    weight=base*support
    scale2=np.array([1.,1.,.80],'f')
    value=(product*scale2).sum(2)*base
    def hist(x):return x.reshape(x.shape[0],24,-1).sum((0,2))
    votes=hist(value)
    weight_per=hist(weight)
    good=(votes>3.)&(votes>.08*weight_per)
    contrary=(votes<-3.)&(votes<-.08*weight_per)
    return dict(pixels=int(field.sum()),witness=int((weight>.2).sum()),mass=scale(weight.sum()),
                advantage=scale(value.sum()/max(1.,weight.sum())),gap=scale(value.sum()),
                votes=int(good.sum()),contrary=int(contrary.sum()),
                positive=scale(votes[good].sum()),negative=scale(-votes[contrary].sum()),
                sectors=[scale(s)for s in votes],horizontal=scale((base*product[:,:,0]).sum()),
                vertical=scale((base*product[:,:,1]).sum()),detail=scale((base*product[:,:,2]).sum()))

def distinct_track(scene,sw,first,second,ids,w=544):
    from Field.sa_geometry import level
    check,parts=level(scene,sw,np.array(first['eye']),first['heading'],sw.pitch,ids,w)
    if not check:return dict(usable=False)
    p,d,right,ix=map(np.concatenate,zip(*parts))
    length=np.linalg.norm(p,axis=1)
    unit=p/length[:,None]
    error=np.linalg.norm(np.cross(unit,d),axis=1)*201.
    yaw=second['heading']-first['heading']
    co,si=math.cos(yaw),math.sin(yaw)
    alt=unit@np.array([[co,si,0.],[-si,co,0.],[0.,0.,1.]])
    pos=np.broadcast_to(np.array(second['eye'],'f'),p.shape)
    _,z,models=scene.trace(pos,alt)
    split=(abs(length-z)>np.maximum(.69,.06*length))&(length>4.5)
    agree=split&(error<1.3)
    bearing=np.arctan2(unit[:,1],unit[:,0])-first['heading']
    bins=np.rint(bearing*(12./math.pi)).astype('i')%24
    sectors=np.bincount(bins[agree],minlength=24)
    return dict(usable=check['accepted'],inliers=check['inliers'],ratio=check['ratio'],views=int(len(set(ix[agree]))),
                distinctive=int(split.sum()),agree=int(agree.sum()),distinctRatio=scale(agree.sum()/max(1,split.sum())),
                azimuths=int((sectors>=4).sum()),residual=scale(np.median(error[agree]))if agree.any()else None)

def challenge(scene,sw,out):
    """Check every strong twin cluster. Decline an ambiguous result.

    Only correct the proposed address when the alternative wins both image
    comparisons and independent tracks on surfaces of different depths.
    """
    if not out.get('accept'):return
    first=out['test']
    started=time.perf_counter()
    peers=twins().infer(first['eye'],first['heading'])
    if not peers:return
    poses=[first]+peers
    strong=[k+1 for k,v in enumerate(peers)if v['models']>=3]
    log=dict(total=len(peers),strong=len(strong),confirmed=False)
    out['twins']=log
    def finish(state):
        log.update(reason=state,seconds=scale(time.perf_counter()-started))
        out['accept']=log['confirmed']
    if len(poses)>128:return finish('crowded')
    candidates=np.array([[*a['eye'],a['heading'],0.,0.]for a in poses],'f')
    from Field.sa_focus import FINE
    _,rank,ix=order_set(scene,sw,candidates,384,FINE,0)
    top=int(ix[0])
    close=[int(j)for k,j in enumerate(ix[1:],1) if rank[0,0]-rank[k,0]<.061]
    log.update(winnerIndex=top,winner=poses[top]['eye'],compared=len(close),gap=scale(rank[0,0]-rank[1,0]))
    if top==0 and not close:
        log['confirmed']=True
        return finish('wide margin')
    if top!=0 and 0 not in close:close.append(0)
    if len(close)>2:return finish('too many indistinguishable alternatives')
    from Field.sa_geometry import indices,level
    ids=sorted(set(range(len(sw.original[0])))-set(indices(sw))-set(indices(sw,phase=.5)))
    if len(ids)<4:return finish('not enough independent bearings')
    winner=poses[top]
    log['proofs']=[]
    for j in close:
        second=poses[j]
        contrast=[comparison(scene,sw,winner,second,w)for w in (384,768)]
        item=dict(other=second['eye'],models=peers[(top or j)-1]['models'],render=contrast)
        log['proofs'].append(item)
        if min(x['witness']for x in contrast)<200 or min(x['advantage']for x in contrast)<=.018:
            return finish('no discriminative texture')
        if any(min(x[k] for k in ('horizontal','vertical','detail'))<=0. for x in contrast):
            return finish('inconsistent edges')
        a=distinct_track(scene,sw,winner,second,ids)
        b=distinct_track(scene,sw,second,winner,ids)
        item.update(candidate=a,rival=b)
        if not a['usable']or a['ratio']<.86 or a['agree']<32 or a['azimuths']<3 or a['views']<3:
            return finish('insufficient distinctive 3-D support')
        if a['distinctRatio']<.64 or a['residual']>.72:return finish('weak distinctive 3-D support')
        if b.get('agree',0)*3+15>a['agree']or b.get('distinctRatio',0.)>.36:
            from Field.sa_contour import arbitrate
            if not arbitrate(scene,sw,winner,second,first['pitch'],item):return finish('two explanations')
    if top:
        from Field.sa_separation import clear_body
        proposal=dict(eye=winner['eye'],heading=winner['heading'],pitch=first['pitch'])
        check,_=level(scene,sw,np.array(winner['eye']),winner['heading'],first['pitch'],indices(sw),512)
        log['recheck']=check
        if not check or not check['accepted']or check['inliers']<1200 or check['ratio']<.92 or check['residual']>.40 or check['sectors']<8:
            return finish('new position rejected')
        if np.linalg.norm(check['shift'][:3])>.04 or abs(check['shift'][3])>.008:return finish('new position unstable')
        if not clear_body(dict(test=proposal)):return finish('new position occupied')
        log['previous']={k:first[k]for k in ('eye','heading','pitch')}
        log['correction']=scale(xy(winner['eye'],first['eye']))
        proposal.update(checks=[check],accepted=True)
        out['test']=proposal
        log['originalTest']=first
        # The original hold and context statistics belong to the initial hypothesis.
        log['originalHold']=out.pop('hold')
        log['originalContext']=out.pop('context')
        out['hold']={};out['context']={}
        out['distinct']='repeated district resolved by non-shared geometry'
    log['confirmed']=True
    return finish('non-shared geometry')
