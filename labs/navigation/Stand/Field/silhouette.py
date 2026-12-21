"""Test a refined pose against visible silhouettes, independently of local feature counts.
Compare actual alignment to circularly shifted contours from the same observation.
"""
from Field.context import directions,polar
from Field import *
from scipy.ndimage import gaussian_filter1d

def contour(scene,pose,sweep):
    t=time.perf_counter();az=960
    latitude=np.linspace(.52,-.64,182)
    angles=pose['heading']+np.arange(az)*math.tau/az
    rays=directions(angles,latitude)
    org=np.broadcast_to(pose['eye'],(rays.size//3,3))
    _,dist=scene.sample(org,rays.reshape(-1,3))
    depth=dist.reshape(len(latitude),az)
    img,visible=polar(sweep.images,sweep.angles,pose['pitch'],az,latitude)
    x=np.arange(az)
    hit=depth>0
    top=hit.argmax(0)
    y=top.clip(6,len(latitude)-7)
    seen=hit.any(0)&(y==top)&(depth[y,x]>=3.)&(depth[y,x]<116.)&visible[y+4,x]&visible[y-4,x]
    seen&=(hit[y+1,x]&hit[y+2,x])&(depth[y+1,x]<130.)
    # Is there a colour change perpendicular to the predicted boundary? Measure sub-column
    # ambiguity with both azimuth shifts and a bank of vertically displaced nulls.
    smooth=gaussian_filter1d(img,.72,axis=0,mode='nearest')
    edge=np.linalg.norm(np.diff(smooth,axis=0),axis=-1)
    lo=np.minimum(edge,100.)
    peak=np.maximum.reduce([np.roll(lo,j,axis=0)for j in (-1,0,1)])
    score=np.minimum(peak/np.maximum(np.mean(peak,axis=0),1.),10.)
    intervals=16
    if seen.sum()<96:return dict(samples=int(seen.sum()),accepted=False,seconds=scale(time.perf_counter()-t))
    obs=score[y-1,x]
    q=x[None,:]
    shifts=np.arange(30,az-28,13)[:,None]
    other=score[y-1,(q+shifts)%az]
    null=other[:,seen].mean(1)
    strata=[];wins=[]
    for i in range(intervals):
        ok=(x//(az//intervals)==i)&seen
        if ok.sum()<16:continue
        proposed=obs[ok].mean()
        chance=np.percentile(other[:,ok].mean(1),95)
        strata.append(i)
        if proposed>max(1.7,chance*1.08):wins.append(i)
    quantile=np.percentile(null,99)
    found=obs[seen].mean()
    margin=found/max(.1,quantile)
    # A horizontal fence alone is not a distinctive skyline.
    relief=np.ptp(np.percentile(y[seen],[5,95]))
    alignment=found/np.maximum(.1,np.median([score[(y-1+j).clip(0,score.shape[0]-1),x][seen].mean()for j in (-6,-4,4,6)]))
    return dict(samples=int(seen.sum()),sectors=len(strata),wins=len(wins),quadrants=len(set(i//4 for i in wins)),
                peak=scale(found),p99null=scale(quantile),
                margin=scale(margin),vertical=scale(alignment),relief=scale(relief),seconds=scale(time.perf_counter()-t))

def alternate(scene,trial,context,sweep):
    """Only revisit proposals with stable geometry in four distinct views."""
    checks=trial.get('checks',[])
    if len(checks)<2 or not checks[-1]or not checks[-1]['accepted']:return False
    last=checks[-1]
    if last['ratio']<.85 or last['sectors']<9 or last['views']<4 or last['inliers']<480:return False
    if np.linalg.norm(last['shift'][:3])>.022 or abs(last['shift'][3])>.004 or last['residual']>.4:return False
    if (context.get('total')or 0.)<.44 or context.get('positive',0)<10:return False
    strata=context.get('witnesses')
    if not strata or len(strata)!=4:return False
    above,far,mid,_=strata
    if far['votes']>=3 and not far['confirmed'] and (far['total']or 0.)<.08:return False
    # A reliable band of high background objects can outweigh bland or repeated asphalt.
    if (last['ratio']>=.92 and context['positive']>=14 and (context.get('p10')or 0.)>.30 and
        above['confirmed']>=12 and above['strong']>=9 and (above['total']or 0.)>.60 and
        mid['confirmed']>=8 and mid['strong']>=5 and mid['pixels']>=900 and (mid['total']or 0.)>.62 and
        far['confirmed']>=2 and (far['total']or 0.)>.60):
        context['basis']='elevated_background'
        return True
    proof=contour(scene,trial,sweep)
    context['contour']=proof
    if (proof['samples']>=380 and proof['wins']>=10 and proof['wins']>=.72*proof['sectors'] and
            proof['quadrants']>=3 and proof['peak']>2.6 and proof['margin']>1.85 and
            proof['vertical']>2.25 and proof['relief']>24):
        context['basis']='silhouette'
        return True
    return False

def evaluate():
    from Field.validation import calibrate,data,labels
    from Field.projected_search import partial_scene
    suite=[('unseen','g6',['U027','U036','U037','U054','U006']),('departures','g2',['D002']),
           ('departures','g6',['D002']),('classic','g2',['W31','W32']),('classic','g6',['W32','W33','W36']),
           ('blind-v2','g6',['W21']),('holdout-v3','g6',['W23'])]
    items=[]
    for tag,version,ids in suite:
        table={r['id']:r['record']for r in read(RUNS/f'{version}-{tag}.json')}
        truth=labels(tag)
        for name,input_ in data(tag):
            if name not in ids:continue
            q=table[name]
            best=max(q.get('attempts',[]),key=lambda a:a.get('context',{}).get('total')or 0,default={})
            if 'eye'not in best.get('test',{}):continue
            pose=best['test'];s=calibrate(input_,tag)
            scene=partial_scene(pose['eye'])
            proof=contour(scene,pose,s)
            del scene
            offset=scale(math.dist(truth[name]['pos'],pose['eye']))
            print(tag,version,name,offset,*[proof.get(k)for k in ('samples','wins','sectors','peak','margin','vertical','relief')],flush=True)
            items.append(dict(tag=tag,version=version,id=name,offset=offset,contour=proof))
            write(CACHE/'silhouette-check.json',items)
if __name__=='__main__':evaluate()
