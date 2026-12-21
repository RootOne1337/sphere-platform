"""Supervised development diagnostics. Never call this module from the blind search.
Use the study subset for calibration and the full reference separately for recall.
"""
from Field.sa_sky_study import *
from Field.sa_skyline import Skyline,query as observed
from Field.sa_metre_pose import channels
from Field.sa_fold import Fold
from scipy.ndimage import gaussian_filter1d as gauss


def filters(group):
    codes,xyz,query,keys,target=get()
    raw=codes[:,:-32].reshape(-1,192,8)
    sky=(np.stack((raw&15,raw>>4),3).reshape(len(raw),192,16).transpose(0,2,1)==15).astype('f')
    def blur(a,s):return gauss(a,s,axis=2,mode='wrap',truncate=2.3)
    def center(a):
        t=a-a.mean(2,keepdims=True)
        return t/np.sqrt((t*t).mean(2,keepdims=True)+.04*(a*a).mean((1,2),keepdims=True)+.001)
    def mu(x):
        return x/np.sqrt((x*x).sum((1,2),keepdims=True)+np.float32(15.))
    def half(x):return (x[:,:,::2]+x[:,:,1::2])*.5
    def norm(a):return mu(half(center(a)))
    def edge(a):
        p=blur(a,.85)
        x=np.roll(p,1,2)-np.roll(p,-1,2)
        y=np.gradient(p,axis=1)
        return np.sqrt(x*x+y*y+.00004)
    def high(x):return x-blur(x,6.)
    img=query@np.asarray([.30,.55,.15],'f')
    lum=blur(np.log(img+12.),.91)[:,::2,::2].copy()
    blue=blur((query[:,:,:,2]-query[:,:,:,0])/(img+24.),.91)[:,::2,::2].copy()
    detail=edge(lum)
    S=sky[:,:8];s=blur(S,.75)
    x=lum[:,:8]
    g=detail[:,:8]
    c=blue[:,:8]
    pairs=[]
    def trial(name,a,b):
        if len(a.shape)!=3 or a.shape[1:]!=b.shape[1:]:raise ValueError((a.shape,b.shape))
        t=time.perf_counter()
        rank=compare(norm(a),norm(b),xyz,target)
        z=[v[0]for v in rank]
        print(name,sum(q<5 for q in z),[q for k,q in zip(keys,z)if k.endswith(('21','22','05'))],round(time.perf_counter()-t,2),flush=True)
        pairs.append(dict(method=name,ranks=rank))
    def sub(a):
        return (a-a.mean(2,keepdims=True))/(a.std(2,keepdims=True)+.03)
    def strength(a,blur=.85,vert=1.):
        p=gauss(a,blur,axis=2,mode='wrap',truncate=2.3)
        dx=np.roll(p,1,2)-np.roll(p,-1,2)
        dy=np.gradient(p,axis=1)
        return np.sqrt(dx*dx+dy*dy*vert**2+.00004)
    def ring(a,method):
        t=center(a)
        if method==0:return mu(half(t))
        d=half(t).clip(-2.8,2.8)
        if method==1:d=np.rint(d*2.5)/2.5
        return mu(d)
    def check(name,a,b):
        if a.shape[1:]!=b.shape[1:]:raise ValueError((a.shape,b.shape))
        u=ring(a,1);v=ring(b,2)
        rank=compare(u,v,xyz,target)
        z=[v[0]for v in rank]
        print(name,sum(q<5 for q in z),sum(q==0 for q in z),[q for k,q in zip(keys,z)if k.endswith(('21','22','05'))],flush=True)
        pairs.append(dict(method=name,ranks=rank))
    if group=='a':
        trial('light',s,x)
        trial('blue',s,c)
        trial('low contrast',s,1./(g+.03))
        trial('above',s,sub(x)-.48*sub(g)+.50*sub(c))
        trial('edge',edge(S),g)
        trial('edge2',edge(S),np.sqrt(g))
        trial('burst',high(s),high(x))
        for level in [30.,84.,212.]:
            a=decode(codes,sky=level)[:,:8]
            trial('simple'+str(level),blur(a,.73),x)
            trial('detail'+str(level),high(blur(a,.77)),high(x))
            trial('strength'+str(level),edge(a),g)
        write(CACHE/'sky-experiment-a.json',dict(keys=keys,pairs=pairs))
    elif group=='b':
        for level in [7.,240.]:
            a=decode(codes,sky=level)[:,:8]
            for vert in [.0,.5,1.0,2.5]:
                fg=strength(a,.85,vert)
                q=strength(x,.85,vert)
                check('l'+str(level)+'v'+str(vert),fg,q)
                if vert>.4:
                    check('m'+str(level)+'v'+str(vert),fg,q+.5*strength(c,.85,vert))
                    check('h'+str(level)+'v'+str(vert),high(fg),high(q))
        for sigma in [.55,1.15,1.7]:
            a=decode(codes,sky=254.)[:,:8]
            check('sky'+str(sigma),strength(S,sigma),strength(x,sigma))
            check('pale'+str(sigma),strength(a,sigma),strength(x,sigma))
            check('dusk'+str(sigma),strength(decode(codes,sky=12.)[:,:8],sigma),strength(x,sigma))
        write(CACHE/'sky-experiment-b.json',dict(keys=keys,pairs=pairs))
    elif group=='c':
        for level in [230.,335.,660.]:
         a=decode(codes,sky=level)[:,:8]
         for sigma in [.55,1.1,1.65]:
            fg=strength(a,sigma,0.)
            q=strength(x,sigma,0.)
            check('l'+str(level)+'s'+str(sigma),fg,q)
            check('c'+str(level)+'s'+str(sigma),fg,q+.60*strength(c,sigma,0.))
            check('r'+str(level)+'s'+str(sigma),np.sqrt(fg),np.sqrt(q))
            if sigma>1.0:check('smooth'+str(level)+'s'+str(sigma),fg,strength(gauss(x,.8,axis=1),sigma,0.))
        write(CACHE/'sky-experiment-c.json',dict(keys=keys,pairs=pairs))
    else:raise ValueError(group)


def map_recall():
    _,_,images,keys,target=get()
    count=read(STAMP)['origin']['count']
    bank=Skyline(count)
    t=time.perf_counter()
    eyes=bank.load(Overlay())
    print('loaded',bank.bytes,scale(time.perf_counter()-t),flush=True)
    tree=cKDTree(eyes)
    results=[]
    for i,key in enumerate(keys):
     a=target[i]
     q=observed(images[i:i+1])[0]
     t=time.perf_counter()
     scores,heads=bank.evaluate(q)
     result=selected(eyes,scores,heads,1600)
     duration=scale(time.perf_counter()-t)
     np.savez(CACHE/f'skyline-{key}.npz',pool=result)
     near=tree.query_ball_point(a[:3],5.)
     ok=[j for j in near if abs(angle(a[3]-heads[j]*(math.tau/WIDTH)))<.138]
     win=max(ok,key=lambda j:scores[j])if ok else None
     row=dict(id=key,best=scale(scores.max()),actual=scale(scores[win])if win is not None else None,rank=int((scores>scores[win]).sum())+1 if win is not None else None,latency=duration)
     print(key,row['rank'],row['actual'],duration,flush=True)
     results.append(row)
    save('sa-skyline-map',dict(samples=len(eyes),bytes=bank.bytes,tests=results,scope='Full reference retrieval only, not a confirmed camera pose. Previously rejected development cases.'))


def photometric_recall():
    target=read(RESULTS/'summary-sa-post-real96-a.json')
    bank=Fold(overlay=Overlay())
    tree=cKDTree(bank.eyes)
    data=[]
    for row in target['cases']:
     key=row['id']
     frames,times=packet(key)
     sw,cal=raw_sweep(frames,times,1)
     raw=record(sw);r=features(raw)
     p=next(x for x in read(NATIVE/f'{key}-truth.json')['skeleton']if x[0]>=0)
     candidates=tree.query_ball_point(p[13:16],5.)
     yaw=math.atan2(p[17],p[16])
     out={};source={}
     for mode in ('contrast','relief'):
        for zone in (0,1,2,3):
            label=mode[0]+str(zone)
            score,head=bank.evaluate(r[mode],mode,zone)
            best=selected(bank.eyes,score,head,1700)
            source[label]=best
            good=[j for j in candidates if abs(angle(head[j]*math.tau/192.-yaw))<.138]
            if good:
                i=good[np.argmax(score[good])]
                out[label]=[int((score>score[i]).sum())+1,scale(score[i]),scale(xy(bank.eyes[i],p[13:16])),scale(angle(head[i]*math.tau/192-yaw))]
     np.savez(CACHE/f'rank-{key}.npz',**source)
     data.append(dict(id=key,inputs=channels(raw),choices=out))
     print(key,[int(out[v][0])if v in out else 0 for v in source],flush=True)
    save('sa-rank-cal',dict(scope='Candidate recall diagnostics at known poses only.',cases=data))


if __name__=='__main__':
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    if sys.argv[1]=='map':map_recall()
    elif sys.argv[1]=='rank':photometric_recall()
    else:filters(sys.argv[1])
