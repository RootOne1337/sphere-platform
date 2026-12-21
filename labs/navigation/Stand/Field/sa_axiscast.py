"""Visual ranking by agreement with the 3-D neighbourhood at multiple candidate poses.
All inputs are a panorama, camera calibration and a map. No course geometry or ground truth.
"""
from Field.sa_seeds import *
from Field.sa_resident import WorldRays,closing
from numba import njit
from scipy.ndimage import gaussian_filter1d

# Rows correspond to the vertical extent of a measured wide panorama.
LAT=np.array([.236,.195,.16,.126,.094,.069,.046,.023,.003,-.017,-.041,-.069,-.101,-.148,-.212,-.33,-.46,-.62,-.80],'f')

def observed(sw,n,lat):
    # Anti-alias in angle. A single-pixel branch or streetlight must not dominate a match.
    im,az=sw.original
    samples,ok=polar(im,az,sw.pitch,n*3,lat,sw.focal640)
    if ok.mean()<.975:raise ValueError('Insufficient azimuth data')
    q=gaussian_filter1d(samples,1.12,axis=1,mode='wrap')[:,::3]
    return np.ascontiguousarray(q,'f')

@njit(cache=True,nogil=True)
def score_all(colors,dist,reference,latitude,span):
    # Compare local differences after removing intensity scale. A separate term is
    # calculated for above-ground rays, so matching asphalt is insufficient.
    n=colors.shape[2];h=colors.shape[1];m=colors.shape[0]
    scores=np.zeros((m,2*span+1,8),'f')
    a=np.empty((h,n),'f')
    v=np.empty((h,n,6),'f')
    t=np.empty_like(v)
    for k in range(-1,m):
        for i in range(h):
            for j in range(n):
                if k<0:r,g,b=reference[i,j,0],reference[i,j,1],reference[i,j,2]
                else:r,g,b=colors[k,i,j,0],colors[k,i,j,1],colors[k,i,j,2]
                a[i,j]=.30*r+.55*g+.15*b
                v[i,j,4]=(r-b)/(a[i,j]+45.)
                v[i,j,5]=(g-.5*(r+b))/(a[i,j]+45.)
        for i in range(1,h-1):
            for j in range(n):
                lo=(j-1+n)%n;hi=(j+1)%n
                x=a[i,hi]-a[i,lo]
                y=(a[i+1,j]-a[i-1,j])*.062/(latitude[i-1]-latitude[i+1])
                z=math.sqrt(x*x+y*y+16.)
                d=a[i,j]-.25*(a[i,hi]+a[i,lo]+a[i-1,j]+a[i+1,j])
                v[i,j,0]=a[i,j]
                v[i,j,1]=x/z
                v[i,j,2]=y/z
                v[i,j,3]=d/math.sqrt(d*d+11.)
        if k<0:
            t[:,:,:]=v
            continue
        for offset in range(-span,span+1):
            count=0.;ws=0.;sa=0.;sb=0.;aa=0.;bb=0.;ab=0.
            ga=0.;gb=0.;grad=0.;hpa=0.;hpb=0.;hp=0.;ea=0.;eb=0.;e=0.
            ca=0.;cb=0.;c=0.;ua=0.;ub=0.;u=0.
            for i in range(1,h-1):
                for j in range(n):
                    d=dist[k,i,j]
                    if d<1.26 or d>144.:continue
                    y=(j-offset+n)%n
                    # A partial camera sweep marks unobserved pixels with a negative input.
                    # Skip their neighbours too because the finite differences use four rays.
                    if reference[i,y,0]<0 or reference[i-1,y,0]<0 or reference[i+1,y,0]<0 or reference[i,(y+1)%n,0]<0 or reference[i,(y-1+n)%n,0]<0:continue
                    # Never treat the reference's solid background as a sky match.
                    w=1. if d>6 else .45
                    if latitude[i]<-.33:w*=.6
                    if not (dist[k,i,(j-1+n)%n] and dist[k,i,(j+1)%n] and dist[k,i-1,j]and dist[k,i+1,j]):w*=.14
                    count+=1
                    ws+=w
                    l=v[i,j,0];r=t[i,y,0]
                    sa+=w*l;sb+=w*r;aa+=w*l*l;bb+=w*r*r;ab+=w*l*r
                    dx=v[i,j,1];dy=v[i,j,2];rx=t[i,y,1];ry=t[i,y,2]
                    left=dx*dx+dy*dy;right=rx*rx+ry*ry;pair=dx*rx+dy*ry
                    ga+=w*left;gb+=w*right;grad+=w*pair
                    # Squared gradients ignore the sign of a bright or shadowed wall.
                    qa=dx*dx-dy*dy;qb=rx*rx-ry*ry
                    ea+=w*qa*qa;eb+=w*qb*qb;e+=w*qa*qb
                    ph=v[i,j,3];qh=t[i,y,3]
                    hpa+=w*ph*ph;hpb+=w*qh*qh;hp+=w*ph*qh
                    if d>10. and d*latitude[i]>-.9:
                        ua+=w*left;ub+=w*right;u+=w*pair
                    for chan in (4,5):
                        l=v[i,j,chan];r=t[i,y,chan]
                        ca+=w*l*l;cb+=w*r*r;c+=w*l*r
            if count<n*h*.085 or ws<40:continue
            lum=(ab-sa*sb/ws)/math.sqrt((max(0.,aa-sa*sa/ws)+ws*9)*(max(0.,bb-sb*sb/ws)+ws*9))
            g=grad/math.sqrt((ga+1)*(gb+1))
            detail=hp/math.sqrt((hpa+.9)*(hpb+.9))
            direction=e/math.sqrt((ea+1)*(eb+1))
            facade=u/math.sqrt((ua+4)*(ub+4))
            chroma=c/math.sqrt((ca+1.)*(cb+1.))
            total=.14*lum+.31*g+.13*detail+.13*direction+.24*facade+.05*chroma
            row=scores[k,span+offset]
            row[0]=total;row[1]=lum;row[2]=g;row[3]=detail;row[4]=direction;row[5]=facade;row[6]=chroma;row[7]=ws/(n*h)
    return scores

def project(scene,query,pts,n,lat,span=1):
    if not len(pts):raise ValueError('Empty pose set')
    base=directions(np.arange(n)*math.tau/n,lat)
    x,y,z=base.reshape(-1,3).T
    block=max(1,min(320,680000//len(x)))
    score=np.empty((len(pts),2*span+1,8),'f')
    for start in range(0,len(pts),block):
        rows=pts[start:start+block];m=len(rows)
        heading=rows[:,3:4]
        c=np.cos(heading);s=np.sin(heading)
        rays=np.empty((m,len(x),3),'f')
        rays[:,:,0]=x*c-y*s;rays[:,:,1]=x*s+y*c;rays[:,:,2]=z
        eyes=np.broadcast_to(rows[:,None,:3],rays.shape)
        pix,d=scene.sample(eyes.reshape(-1,3),rays.reshape(-1,3))
        score[start:start+m]=score_all(pix.reshape(m,len(lat),n,3),d.reshape(m,len(lat),n),query,lat,span)
    return score

def order_set(scene,sw,pts,n=144,lat=LAT,span=1):
    ref=observed(sw,n,lat)
    raw=project(scene,ref,pts,n,lat,span)
    f=raw[:,:,0].argmax(1);m=np.arange(len(f))
    out=pts.copy()
    # Column j at this heading is compared to query column j - offset.
    out[:,3]+=(f-span)*math.tau/n
    scores=raw[m,f]
    out[:,4]=scores[:,0]
    ids=np.argsort(-scores[:,0])
    return out[ids],scores[ids],ids

def merge(data):
    groups=[data['iter3'][:230],data['seeds'][:230],data['coarse'][:2150],data['candidates'][:15]]
    # Group near-identical proposals before casting over the scene.
    v=np.asarray(np.vstack([v[:,:6] for v in groups if len(v)]),'f')
    q=np.round(v[:,:3]*1.3).astype('i8')
    codes=(((q[:,0]*20000+q[:,1])*3500+q[:,2])*156+np.rint(v[:,3]*(151./math.tau))%151).astype('i8')
    return v[np.sort(np.unique(codes,return_index=True)[1])]

def benchmark(scene,name,run,n=144):
    p=cache('p1',name)
    if not p.exists():return
    dest=cache(run,name)
    if not dest.exists():
        sw,_=raw_sweep(*packet(name),1)
        with np.load(p,allow_pickle=False)as data:pts=merge(data)
        start=time.perf_counter()
        values,evidence,ids=order_set(scene,sw,pts,n)
        elapsed=scale(time.perf_counter()-start)
        np.savez(dest,values=values,evidence=evidence,ids=ids,elapsed=elapsed,source=digest(p),code=digest(Path(__file__)))
    with np.load(dest,allow_pickle=False)as data:
        if str(data['source'])!=digest(p):raise ValueError('Input changed')
        truth=read(NATIVE/f'{name}-truth.json')
        q=next(s for s in truth['skeleton']if s[0]>=0)
        v=data['values'];e=data['evidence']
        dist=np.linalg.norm(v[:,:3]-q[13:16],axis=1);delta=abs((v[:,3]-q[9]+math.pi)%math.tau-math.pi)
        ix=(dist<9.)&(delta<.17)
        if ix.any():
            best=np.flatnonzero(ix)[0]
            print(name,float(data['elapsed']),len(v),int(best),scale(dist[best]),scale(delta[best]),scale(v[best,4]),scale(v[0,4]),[int(i)for i in (e>e[ix].max(0)).sum(0)[:7]],flush=True)
        else:print(name,float(data['elapsed']),'miss',flush=True)

if __name__=='__main__':
    with closing(WorldRays())as world:
        for key in sys.argv[2:]or [f'district-{k:02d}'for k in range(24)]+[f'offset-{k:02d}'for k in range(14)]:
            benchmark(world,key,sys.argv[1])
