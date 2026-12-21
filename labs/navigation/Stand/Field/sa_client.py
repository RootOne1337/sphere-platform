"""Diagnostic only. Can the map recover the same site from short independent client observations?
The three survey coordinates are rounded earlier estimates, with no server ground truth.
A site vote never authorizes motion.
"""
from Field.sa_places import *
def catalogue():
 examples=read(RUNS/'g6-real.json')
 r2=read(RUNS/'grip-02-10.json')['inference']['fix']['eye']
 r3=next(v['record']['fix']['eye']for v in examples if v['id']=='bundle-03-10')
 r16=next(v['record']['fix']['eye']for v in read(RUNS/'g5-partial.json')if v['id']=='R16')
 xyz=np.array([r2,r3,r16])
 xyz[:,:2]=np.round(xyz[:,:2])
 xyz[:,2]=np.round(xyz[:,2]*4)*.25-1.6
 return np.vstack([xyz,fixtures()])

from Field.archive import captures
from Field.source_sweep import extract
from Field.context import masked_contrast
from Field.refine import fit,measure
from Field.sa_vision import expose
from functools import lru_cache

@lru_cache(maxsize=12)
def samples(pitch):
    # The centre offset is visible in archived frames, even after resizing to 640 by 360.
    phi=np.arange(WIDTH)*math.tau/WIDTH
    y=LEVELS[:,None];x=np.cos(phi)*np.cos(y);z=np.sin(y)
    q=math.radians(pitch);depth=x*math.cos(q)+z*math.sin(q)
    f=204.5/np.maximum(depth,.03)
    u=319.6-f*np.sin(phi)*np.cos(y)
    v=170.5-f*(z*math.cos(q)-x*math.sin(q))
    valid=(depth>.025)&(u>3)&(u<636)&(v>3)&(v<356)
    return u.astype('f'),v.astype('f'),valid

def query(img,pitch):
    u,v,m=samples(pitch)
    rgb=cv2.remap(img,u,v,cv2.INTER_LINEAR)[:,:,::-1].astype('f')
    a=masked_contrast(rgb,m)*m
    return fft.rfft(a/(np.linalg.norm(a)+1.e-6),axis=1).conj()

class Register:
    def __init__(self):
        bank=Places(catalogue())
        self.bank=bank
        self.n=bank.places
        self.centres=np.asarray([np.median(bank.eyes[bank.group==i],axis=0)for i in range(self.n)])
        self.ref=bank.ref
        self.energy=fft.rfft(fft.irfft(bank.ref,axis=2)**2,axis=2)
        self.pitches=(-14.,-8.,-20.,-3.,2.)
        self.local={}
        for tilt in self.pitches:
            mask=fft.rfft(samples(tilt)[2].astype('f'),axis=1).conj()
            value=fft.irfft((self.energy*mask).sum(axis=1),axis=1)
            self.local[tilt]=np.maximum(value,.13)**-.5
    def rank(self,images):
        scores=[];dirs=[];angles=[]
        ref=self.ref
        for image in images:
            q=np.stack([query(image,a)for a in self.pitches])
            corr=fft.irfft(np.einsum('npw,bpw->bnw',ref,q),axis=2)
            for x,t in enumerate(self.pitches):corr[x]*=self.local[t]
            peak=corr.max(axis=2)
            best=peak.argmax(axis=0)
            row=np.arange(len(best))
            scores.append(peak[best,row]);dirs.append(corr[best,row].argmax(axis=1))
            angles.append(np.radians(self.pitches)[best])
        scores=np.array(scores)
        ranks=np.mean(np.sort(scores,axis=0)[len(images)//5:],axis=0)
        out=[]
        for i in np.argsort(-ranks):
            group=int(self.bank.group[i])
            if any(r['place']==group for r in out):continue
            out.append(dict(place=group,score=scale(ranks[i]),eye=self.bank.eyes[i].tolist(),
                angles=[angle(a[i]*math.tau/WIDTH)for a in dirs],pitch=[a[i]for a in angles],scores=scores[:,i].round(5).tolist()))
        return out

def inputs(idx,origin=0.,seconds=4.8,views=7):
    info=read(RUNS/f'archive-{idx:02d}.json')
    seq=info['selectedFrames'];t=np.array([v['t']for v in seq])
    ids=np.unique(np.argmin(abs(np.linspace(origin,origin+seconds,views)[:,None]-t),axis=1))
    take=[seq[j]for j in ids]
    if len(take)<views-1:raise ValueError('Insufficient footage')
    src=captures()[idx]
    if info['sha256']!=digest(src):raise ValueError('Unexpected recording')
    frames=extract(src,{v['i']:v['t']for v in take})
    return [frames[v['i']]for v in take],dict(id=info['id'],sha256=info['sha256'],times=[v['t']for v in take],
              span=scale(take[-1]['t']-take[0]['t']),sampleIds=[v['i']for v in take])

def clip_pose(scene,im,seed,h,pitch,*,focal=204.5,cy=170.5):
    # For archived Android frames, align the optical axis with the ray caster, leaving the view unchanged.
    eye=np.array(seed,dtype=float);trace=[]
    stable=False
    start=time.perf_counter()
    for w in (256,336,400,480):
        height=w*9//16;f=w*focal/640
        rgb,depth,rays=scene.view(eye,h,pitch,w=w,h=height,focal=f)
        g=gray(cv2.resize(im,(w,height),interpolation=cv2.INTER_AREA))
        raw=cv2.warpAffine(g,np.float32([[1,0,-.1*w/640],[0,1,(179.5-cy)*w/640]]),(w,height),flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
        pair=measure(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),expose(raw),depth,rays,h,pitch,w,f,0)
        if pair is None:break
        q=fit([pair],nearest=.85)
        if not q:break
        trace.append(q)
        d=np.asarray(q['shift'])
        if np.linalg.norm(d[:3])>1.3 or abs(d[2])>.37 or abs(d[3])>.12 or abs(d[4])>.098:break
        if q['inliers']<23 or q['ratio']<.18:break
        eye+=d[:3];h=angle(h+d[3]);pitch+=d[4]
        stable=w==480
    return dict(eye=eye.tolist(),az=h,pitch=pitch,finished=stable,trace=trace,seconds=scale(time.perf_counter()-start))

def credible(row):
    if not row['finished']or len(row['trace'])!=4:return False
    for z in row['trace'][-2:]:
        if (z['ratio']<.70 or z['residual']>.52 or z['inliers']<125
            or z['spread']<.02 or z['sectors']<3):return False
    return bool(np.linalg.norm(z['shift'][:3])<=.060)

def consensus(rows,*,heldout=False,required=0,diameter=.20):
    # A sequence of repeated screenshots must never become three independent bearings.
    from itertools import combinations
    for size in range(len(rows),2,-1):
        for c in combinations(rows,size):
            if heldout and not any(r.get('heldout')for r in c):continue
            if required and sum(bool(r.get('usable'))for r in c)<required:continue
            sep=[abs(math.degrees(angle(u['az']-v['az'])))for u,v in combinations(c,2)]
            if min(sep)<12 or max(sep)<55:continue
            pts=np.array([r['eye']for r in c])
            gap=np.linalg.norm(pts[:,None]-pts[None,:],axis=2).max()
            if gap>diameter:continue
            return dict(cameraXYZ=[scale(x)for x in np.median(pts,axis=0)],
                frames=[r['frame']for r in c],spanDeg=scale(max(sep)),diameter=scale(gap))

def decide(bank,images,exclude=None):
    if not 3<=len(images)<=9:raise ValueError('Expected 3..9 samples')
    tic=time.perf_counter()
    rank=[r for r in bank.rank(images)if r['place']!=exclude]
    top=rank[0];place=top['place'];gap=top['score']-rank[1]['score']
    result=dict(group=place,score=top['score'],margin=scale(gap),
        rankSeconds=scale(time.perf_counter()-tic),fix=None)
    rows=[];probes=[]
    if top['score']<.33 or gap<.06:result['reason']='weak-candidate'
    else:
        centre=bank.centres[place]
        scene=partial_scene(centre)
        for j,(im,az,tilt)in enumerate(zip(images,top['angles'],top['pitch'])):
            step=clip_pose(scene,im,centre,az,tilt)
            rows.append(dict(frame=j,credible=credible(step),**step))
        result['fix']=consensus([r for r in rows if r['credible']])
        # The strongest off-centre template can see past an occluder. Each frame gets at most
        # one extra initialisation, no change to the quality tests and no extra vote.
        if result['fix']is None and xy(centre,top['eye'])>.25:
            pending=[r for r in rows if not r['credible']]
            occupied=[r['az']for r in rows if r['credible']]
            def diversity(row):
                j=row['frame']
                sep=min((abs(angle(top['angles'][j]-a))for a in occupied),default=2.)
                return min(1.7,sep)+.20*top['scores'][j]
            for _ in range(min(3,len(pending))):
                row=max(pending,key=diversity)
                pending.remove(row)
                occupied.append(top['angles'][row['frame']])
                j=row['frame']
                step=clip_pose(scene,images[j],top['eye'],top['angles'][j],top['pitch'][j])
                probes.append(dict(frame=j,credible=credible(step),**step))
                if credible(step):
                    row.update(retry=True,credible=True,**step)
                    result['fix']=consensus([r for r in rows if r['credible']])
                    if result['fix']:break
        result['reason']='consistent'if result['fix']else'insufficient-independent-views'
    result.update(retries=len(probes),valid=sum(r['credible']for r in rows),seconds=scale(time.perf_counter()-tic))
    return result,dict(rows=rows,probes=probes)

SELECTED=[(2,32.66,0),(3,4.62,1),(7,40.36,1),(16,4.68,2),(19,6.622,2),
          (1,5.384,None),(6,6.90,None),(14,8.22,None)]

def experiment(name,selection):
    tic=time.perf_counter();bank=Register();setup=time.perf_counter()-tic
    samples=[];decisions=[]
    raw=RUNS/f'{name}-checks.json'
    if raw.exists():raise FileExistsError(raw)
    for i,t,exclude in selection:
        t0=time.perf_counter()
        images,info=inputs(i,t);decode=time.perf_counter()-t0
        result,rows=decide(bank,images)
        minus=None
        if exclude is not None:minus,_=decide(bank,images,exclude)
        e2e=scale(result['seconds']+info['span'])
        decisions.append(dict(**info,readAndHash=scale(decode),decision=result,
                observationAndCompute=e2e,removed=exclude,without=minus))
        samples.append(dict(id=info['id'],**rows))
        print(i,result['score'],result['margin'],result['group'],result['valid'],result['fix'],e2e,
             minus['reason']if minus else '-',flush=True)
    write(raw,samples)
    save(name,dict(centres=bank.centres.tolist(),setup=scale(setup),bytes=bank.bank.size,
        source=digest(Path(__file__)),trace=digest(raw),results=decisions,
        evidence='Archive consistency only. No known server XYZ or command output. R02, R03 and R16 supplied the rounded first three references. Other seven are lab fixtures. Reported time combines recorded span and warm computation, excluding archive I/O, hash check and setup.'))
if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[2]not in ('selected','start'):raise SystemExit('sa_client <version> selected|start')
    experiment(sys.argv[1],SELECTED if sys.argv[2]=='selected'else[(i,0.,None)for i in range(len(captures()))])
