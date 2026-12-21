"""Independent directional checks at predicted occluding edges in withheld camera cuts."""
import numpy as np
import cv2,math
from concurrent.futures import ThreadPoolExecutor
from Field import scale
from Field.sa_landmarks import unused
from Field.sa_vision import gray,expose

def normals(v):
    x=cv2.Sobel(v,cv2.CV_32F,1,0,ksize=3,scale=.125)
    y=cv2.Sobel(v,cv2.CV_32F,0,1,ksize=3,scale=.125)
    g=np.sqrt(x*x+y*y+.00001)
    return np.dstack((x/g,y/g)),g

def slice_edges(d,r,img,other=None):
    h,w=d.shape
    # Strong depth changes, including sky transitions. Select by geometry only.
    depth=np.where(d>0,d,np.float32(165.))
    z=np.log(np.maximum(1.,depth))
    a=cv2.GaussianBlur(z,(3,3),.66)
    n,m=normals(a)
    edges=cv2.Canny(np.uint8(a*45),15,31,L2gradient=True)
    lo=cv2.erode(depth,None)
    keep=(edges>0)&(m>.085)&(lo>3.5)&(lo<139.)&(r[:,:,2]*lo>-.95)
    if other is not None:
        # A silhouette within a few pixels in both hypotheses cannot arbitrate.
        alt=np.where(other>0,other,np.float32(165.))
        radius=max(2,round(w*.006))
        close=np.ones((2*radius+1,2*radius+1),'B')
        hi=cv2.dilate(alt,close)
        low=cv2.erode(alt,close)
        keep&=(hi<1.17*low)&(np.maximum(hi,lo)>1.10*np.minimum(low,lo))
    keep[:17]=False;keep[-17:]=False;keep[:,:17]=False;keep[:,-17:]=False
    y,x=np.nonzero(keep)
    if len(x)<8:return
    q=lo[y,x,None]*r[y,x]
    uv=np.column_stack((x,y)).astype('f')-.5
    direction=n[y,x]
    # Compare unoriented observed gradients so a light-to-dark edge can switch sign.
    obs=expose(gray(cv2.resize(img,(w,h),interpolation=cv2.INTER_AREA)))
    b=cv2.GaussianBlur(obs.astype('f'),(5,5),.85)
    nn,g=normals(b)
    local=cv2.GaussianBlur(g,(13,13),2.3)
    v=g/(.65+g+.50*local)
    ex=np.dstack((nn[:,:,0]**2*v,nn[:,:,1]**2*v,nn[:,:,0]*nn[:,:,1]*v))
    taps=np.array([0.,-5.,5.,-10.,10.],'f')[:,None]+np.array([-.96,0.,.96],'f')[None,:]
    pos=uv[:,None,:]+direction[:,None,:]*taps.reshape(1,-1,1)
    result=cv2.remap(ex,pos,None,cv2.INTER_LINEAR)
    dx,dy=direction.T
    weights=np.stack((dx*dx,dy*dy,2.*dx*dy),1)
    score=np.einsum('ijk,ik->ij',result,weights).reshape(-1,5,3).max(2)
    return q,score,m[y,x]

def inspect(scene,sw,pose,w=512,*,against=None):
    ids=unused(sw)
    if len(ids)<5:return {}
    if len(ids)>9:ids=[ids[i]for i in np.rint(np.linspace(0,len(ids)-1,9)).astype(int)]
    eye=np.asarray(pose['eye'],'d');images,angles=sw.original
    def view(j):
        az=pose['heading']+angles[j]
        _,d,r=scene.view(eye,az,pose['pitch'],w=w,h=w*9//16,focal=sw.focal640*w/640.)
        other=None
        if against is not None:
            _,depth,_=scene.view(np.asarray(against['eye'],'d'),against['heading']+angles[j],
                         pose['pitch'],w=w,h=w*9//16,focal=sw.focal640*w/640.)
            other=depth.astype('f')
        row=slice_edges(d.astype('f'),r,images[j],other)
        if row is not None:return *row,np.full(len(row[0]),j)
    if getattr(scene,'threads',1)>1:
        with ThreadPoolExecutor(max_workers=3)as workers:rows=[r for r in workers.map(view,ids)if r is not None]
    else:rows=[r for r in map(view,ids)if r is not None]
    if not rows:return {}
    q,s,p,k=map(np.concatenate,zip(*rows))
    # One observation per 40 cm cube, chosen by depth contrast, never by image similarity.
    j=np.argsort(-p)
    _,a=np.unique(np.floor(q[j]/.4).astype('i'),axis=0,return_index=True)
    idx=j[a];q=q[idx];s=s[idx];k=k[idx]
    dist=np.linalg.norm(q,axis=1)
    bins=np.floor((np.arctan2(q[:,1],q[:,0])-pose['heading'])*12/math.pi).astype(int)%24
    margin=s[:,0]-s[:,1:].max(1)
    good=(s[:,0]>.46)&(margin>.135)
    def count(mask):
        n=int(mask.sum())
        if not n:return dict(n=0)
        hits=mask&good
        h=np.bincount(bins[hits],minlength=24)
        cells=np.unique(np.floor(q[hits]/4.).astype('i'),axis=0)
        m=s[mask].mean(0)
        return dict(n=n,agree=int(hits.sum()),fraction=scale(hits.sum()/n),score=scale(m[0]),
                    lift=scale(m[0]-max(m[1:])),views=len(np.unique(k[hits])),cells=len(cells),
                    sectors=int((h>=3).sum()),limit=int(np.minimum(h,12).sum()))
    return dict(all=count(dist>0),near=count(dist<=28.),far=count(dist>28.),upper=count(q[:,2]>1.))

def stable(r):
    return bool(r and r['accepted'] and r['views']>=5 and r['sectors']>=8 and r['ratio']>=.90
                and r['inliers']>=1900 and r['residual']<=.46 and np.linalg.norm(r['shift'][:3])<.009
                and max(abs(x)for x in r['shift'][3:])<.0026)

def support(row,distance):
    if not row:return False
    a,n,f=(row[k]for k in ('all','near','far'))
    if min(z.get('agree',0)for z in (a,n,f))<40:return False
    if a['agree']<180 or a['limit']<96 or a['cells']<45 or a['views']<5 or a['sectors']<8:return False
    if n['cells']<10 or n['sectors']<3 or f['cells']<30 or f['sectors']<7:return False
    if n['lift']<.052 or a['fraction']<.075:return False
    # When visibility in the distance is poor, require a much higher local
    # margin and a distinct lead over the surrounding translated poses.
    return bool((a['lift']>=.033 and f['lift']>=.018 and n['agree']>=55)
          or(distance>=.095 and a['limit']>=155 and n['lift']>=.11 and f['lift']>.004))

def verify(scene,sw,out):
    if out.get('accept')or out.get('collision')or out.get('twins'):return
    h=out.get('hold')or{};a=out.get('objects')or{}
    if not stable(h.get('check'))or not stable(a.get('check')):return
    if h['all']['spread']<8 or h['near']['agree']<1850:return
    if (out.get('context',{}).get('total')or 0.)<.37:return
    from Field.sa_separation import competition,clear_body
    if not clear_body(out):return
    cmp=out.get('translations')or competition(scene,sw,out['test'])
    out['translations']=cmp
    d=cmp['difference']
    if cmp['rank']!=1 or cmp['count']<36 or min(d[0],d[2],d[3])<.04:return
    q=inspect(scene,sw,out['test'])
    out['contours']=q
    if h['above']['agree']<10:
        # A foggy or monotone facade can have very few triangulated features.
        # Require the mapped upper occlusions to be visible all around instead.
        high=(q or{}).get('upper',{})
        if high.get('agree',0)<240 or high['sectors']<12 or high['cells']<64 or high['lift']<.045:return
        if h['near']['ratio']<.97 or h['check']['ratio']<.96 or a['check']['ratio']<.96:return
    if support(q,min(d[0],d[2],d[3])):
        out.update(accept=True,occluding=True)
        return
    # Flat roads may have almost no triangulated buildings. In that case
    # require the same angular structure at two scales and beyond the verge.
    if min(d[0],d[2],d[3])<.09 or h['all']['spread']<11 or h['near']['agree']<2650:return
    if min(h['check']['ratio'],a['check']['ratio'])<.97 or h['near']['ratio']<.98:return
    def broad(m):
        x,y,z=(m.get(k)or{}for k in ('all','far','upper'))
        return (x.get('agree',0)>=320 and x['sectors']>=16 and x['cells']>=100 and x['views']>=7
              and y.get('agree',0)>=210 and y['sectors']>=12 and y['cells']>=72
              and z.get('agree',0)>=125 and z['sectors']>=9 and min(t['lift']for t in (x,y,z))>=.018)
    if not q or not broad(q):return
    from Field.sa_verge import observe
    proof=observe(scene,sw,out['test'])
    g=proof.get('all')or{}
    if g.get('agree',0)<220 or g['margin']<.33 or g['sectors']<15 or g['cells']<48:return
    out['edgeScales']=dict(foreground=proof,high=inspect(scene,sw,out['test'],640))
    if broad(out['edgeScales']['high']):out.update(accept=True,distinct='two-scale distant contours and fixed foreground')

def arbitrate(scene,sw,winner,rival,pitch,proof):
    """Resolve only a lopsided set of three-dimensional votes.
    No interior point of a common building can support this decision.
    """
    a,b=proof['candidate'],proof['rival']
    if (a['ratio']<.97 or a['agree']<50 or a['distinctRatio']<.90 or a['azimuths']<3
            or a['residual']>.45 or b.get('ratio',0.)>.65 or b.get('agree',0)*2>a['agree']):return False
    low,high=proof['render']
    if min(low['advantage'],high['advantage'])<.065 or high['votes']<12 or high['contrary']>1:return False
    x=inspect(scene,sw,dict(winner,pitch=pitch),against=rival)
    if not x or x['all'].get('agree',0)<12:return False
    y=inspect(scene,sw,dict(rival,pitch=pitch),against=winner)
    proof['exclusive']=dict(first=x,second=y)
    u=x['all'];v=(y or{}).get('all',{})
    return bool(v.get('n',0)>=80 and u['n']>=170 and u['sectors']>=2 and u['cells']>=8 and u['views']>=3
          and u['agree']>=4*v['agree']+4 and u['score']>=v['score']+.080 and u['lift']>=v['lift']+.025)
