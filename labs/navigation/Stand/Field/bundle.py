"""Bundle adjacent rays from a real capture. Estimate calibration using only the overlapping pixels."""
from Field.source_sweep import *
from scipy.optimize import least_squares

def select(idx,seconds,k=12):
    tag=f'R{idx:02d}'
    arc=read(RUNS/f'archive-{idx:02d}.json')
    req=rotations(arc['selectedFrames'],seconds)
    if not req:return
    chunk=[r for r in arc['selectedFrames']if req[0]['t']<=r['t']<=req[-1]['t']]
    angles=np.array([v['yaw']for v in chunk])
    indices=np.unique([np.argmin(abs(angles-a))for a in np.linspace(angles[0],angles[-1],k)])
    take=[chunk[i]for i in indices]
    imgs=extract(captures()[idx],{r['i']:r['t']for r in take})
    return [imgs[v['i']]for v in take],np.radians(angles[indices]-angles[0]),dict(id=tag,sha256=arc['sha256'],
            frames=[v['i']for v in take],seconds=scale(take[-1]['t']-take[0]['t']),start=take[0]['t'])

def unit_rays(px,az,pitch,f):
    x=(px[:,0]-319.5)/f;y=(px[:,1]-179.5)/f
    c=np.cos(az);s=np.sin(az);ca=np.cos(pitch);sa=np.sin(pitch)
    return unit(np.column_stack((c*(ca+y*sa)+s*x,s*(ca+y*sa)-c*x,sa-y*ca)))

def adjust(images,initial,*,gap_limit=106,pair_limit=77):
    n=len(images)
    key=[features(gray(im))for im in images]
    matches=[];counts=[]
    for i in range(n):
        for j in range(i+1,n):
            gap=abs(math.remainder(initial[i]-initial[j],math.tau))
            if gap>math.radians(pair_limit):continue
            hit=candidates(key[i],key[j])
            if hit is None:continue
            u,v=hit
            # Suppress HUD anchors and unrelated texture matches before fitting the camera.
            shift=np.linalg.norm(u-v,axis=1)
            coarse=unit_rays(u,initial[i],-.205,201.)-unit_rays(v,initial[j],-.205,201.)
            take=np.flatnonzero((shift>max(3.,gap*80.))&(np.linalg.norm(coarse,axis=1)<.23))
            if len(take)<7:continue
            if len(take)>82:take=take[np.linspace(0,len(take)-1,82).astype(int)]
            matches.extend((i,j,u[t],v[t])for t in take);counts.append((i,j,len(take)))
    if not matches:raise ValueError('no_relative_pairs')
    ii,jj,u,v=map(np.asarray,zip(*matches))
    def parse(p):return np.r_[0,p[:n-1]],p[n-1:-1],p[-1]*201.
    def raw(p):
        a,b,f=parse(p)
        return unit_rays(u,a[ii],b[ii],f)-unit_rays(v,a[jj],b[jj],f)
    def cost(p):
        a,b,f=parse(p)
        return np.r_[raw(p)[use].ravel(),np.diff(b)*.071,(a-initial)*.018,(f-201)*.0004]
    use=np.full(len(ii),True)
    p=np.r_[initial[1:],np.full(n,-.21),1.]
    for delta in (.022,.006,.003):
        res=least_squares(cost,p,loss='soft_l1',f_scale=delta,max_nfev=25)
        p=res.x
        use=np.linalg.norm(raw(p),axis=1)<max(.012,delta*1.6)
    a,b,f=parse(p)
    err=np.linalg.norm(raw(p)[use],axis=1)
    # Check that every retained frame is linked by actual pixel evidence.
    edges=[(i,j)for i,j,_ in counts if np.sum((ii==i)&(jj==j)&use)>=5]
    seen={0}
    for _ in range(n):
        for i,j in edges:
            if i in seen or j in seen:seen.update((i,j))
    gap=np.max(np.diff(np.r_[np.sort(a%math.tau),np.min(a%math.tau)+math.tau]))
    if len(seen)!=n:raise ValueError('disconnected_overlap')
    if not 135<f<390 or max(abs(b))>.7:raise ValueError('bad_intrinsics')
    if gap>math.radians(gap_limit)or len(err)<130 or np.median(err)>.008:raise ValueError('insufficient_coverage')
    return a,b,f,dict(focal=scale(f),angles=np.degrees(a).round(3).tolist(),pitch=b.round(5).tolist(),edges=len(edges),
              matches=len(err),p50px=scale(np.median(err)*f),maxGapDeg=scale(math.degrees(gap)))

def canonical(images,a,b,f):
    # Reproject to a common pitch. Sample directly from a measured image for each output ray.
    aim=float(np.median(b))
    yy,xx=np.mgrid[0:360,0:640]
    x=(xx-319.5)/F;y=(yy-179.5)/F
    frames=[]
    for j in range(len(images)):
        dp=aim-b[j]
        z=math.cos(dp)+y*math.sin(dp)
        u=319.5+f*x/z
        v=179.5+f*(y*math.cos(dp)-math.sin(dp))/z
        frames.append(cv2.remap(images[j],u.astype('f'),v.astype('f'),cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE))
    return frames,a,aim

def infer(bank,idx,seconds,*,k=12,tag='bundle'):
    data=select(idx,seconds,k)
    if data is None:return
    images,heads,report=data
    clock=time.perf_counter()
    try:
        a,b,f,cal=adjust(images,heads)
        report.update(calibration=cal)
        print(idx,report['seconds'],'f',cal['focal'],'err',cal['p50px'],'matches',cal['matches'],'pitch',min(b),max(b),flush=True)
        images,az,pitch=canonical(images,a,b,f)
        hits,perf=bank.locate(images,k=256,calibrated=(az,pitch))
        report.update(hits=list(map(asdict,hits)),ranking=scale(time.perf_counter()-clock))
        print('closest guess',hits[0],'time',report['ranking'],flush=True)
        sweep=observe(images,calibrated=(az,pitch))
        scene=new_scene(hits[0].eye)
        check=verify(scene,hits[0],sweep)
        report.update(attempt=check,elapsed=scale(time.perf_counter()-clock))
        print('check',report['elapsed'],str(check['seed'])[:120],str(check['checks'][-1])[:118],flush=True)
    except ValueError as ex:
        report.update(error=str(ex))
        print('failed',idx,seconds,ex,flush=True)
    write(RUNS/f'{tag}-{idx:02d}-{seconds}.json',report)
    return report

if __name__=='__main__':
    bank=Packed()
    for i in list(map(int,sys.argv[1:])) or range(len(captures())):
        for period in (10,22):infer(bank,i,period)
