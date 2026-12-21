"""Keep right on measured four-lane through segments. Prepare a left turn before the junction.
The inspector uses finite segments and observed paint, independent of the pilot or its commanded offsets.
"""
from Field.strip import *
from Field.axis_audit import score as axis_score
from Field.scooter import BIKE,HALF

def trim(ref,end):
    return Arc([p for p,u in zip(ref.p,ref.s)if u<end-.005]+[ref.at(end)])

def timed_sections(segments,finish):
    parts=[]
    for row in segments:
        if not row['dual']or row['start']>=finish:continue
        lo=row['start'];hi=min(row['end'],finish)
        enter=row['entry'];leave=row['exit']if (row['end']<finish+.2)else 0.
        # This version permits an exit via the inner lane only before a left turn.
        # Right turns require explicit geometry in the target street.
        if (enter<0 or leave<0):raise ValueError('Right-hand junction needs a lane connector')
        begin=lo+18 if enter else lo
        full=begin+43 if enter else lo
        end=hi-20 if leave else hi
        last=end-43 if leave else hi
        if last<=full:raise ValueError('Not enough distance to change lanes')
        parts.append(dict(lo=lo,begin=begin,full=full,last=last,end=end,hi=hi,offset=row['offset']))
    return parts

def trend(s,parts):
    def ease(t):
        k=np.clip(t,0.,1.)
        return k*k*k*(10.-15.*k+6.*k*k)
    amount=np.zeros_like(s);reference=np.full_like(s,2.48);intervals=np.zeros(s.shape,dtype=bool)
    for p in parts:
        interval=(s>=p['lo'])&(s<=p['hi']+.001)
        enter=(ease((s-p['begin'])/(p['full']-p['begin']))if p['begin']!=p['full']else 1.)
        leave=(ease((p['end']-s)/(p['end']-p['last']))if p['last']!=p['end']else 1.)
        amount+=np.minimum(enter,leave)*interval
        reference[interval]=p['offset'];intervals|=interval
    return amount,reference,intervals

def align(axis,pos):
    return np.concatenate([axis.audit(pos[i:i+400])[1]for i in range(0,len(pos),400)])

def path(mesh,ref,parts):
    inner=adapt(mesh,offset_fillet(ref))
    s=np.linspace(0,inner.total,1+math.ceil(inner.total/.35))
    pos=np.array([inner.at(u)for u in s])
    along=align(Axis(ref),pos[:,:2])
    amount,outer,_=trend(along,parts)
    angles=np.unwrap([inner.heading(u,3.8)for u in s])
    heading=gaussian_filter1d(angles,4.0,mode='nearest')
    normal=np.c_[np.sin(heading),-np.cos(heading),np.zeros(len(s))]
    dist=amount*(outer-2.48)
    shifted=pos+dist[:,None]*normal
    line=Arc(shifted)
    return adapt(mesh,line)

def inspect(trace,ref,parts,survey,*,projector=None):
    a=np.asarray(trace)
    axis=Axis(ref);p=a[:,1:3]
    side=np.c_[np.sin(a[:,4]),-np.cos(a[:,4])]
    forward=np.c_[np.cos(a[:,4]),np.sin(a[:,4])]
    length=BIKE['size'][1]/2
    pts=[p]+[p+side*i+forward*j for i in (-HALF,HALF)for j in (-length,0,length)]
    q=np.concatenate(pts)
    if projector is None:
        rows=[axis.audit(q[i:i+512])for i in range(0,len(q),512)]
        lat=np.hstack([r[0]for r in rows]).reshape(len(pts),-1)
        along=np.hstack([r[1]for r in rows]).reshape(len(pts),-1)
    else:
        lat,along=(r.reshape(len(pts),-1)for r in projector(axis,q))
    progress=along[0];u=survey['s']
    idx=np.minimum(len(u)-1,np.maximum(0,np.rint((along-u[0])/(u[1]-u[0])).astype(int)))
    amount,desired,parts_mask=trend(progress,parts)
    hold=parts_mask&(amount>=.999)
    change=parts_mask&(amount>0)&(amount<.999)
    inside=parts_mask&(amount==0)
    present=survey['visible'][idx].all(0)
    outer=np.min(np.minimum(lat-survey['middle'][idx],survey['edge'][idx]-lat),axis=0)
    delta=np.r_[0,np.diff(a[:,7])]
    def metres(k):return scale(delta[k].sum())
    verify=hold&present
    cross=outer<0.
    wrong=verify&cross
    # Compare complete footprint to the graph as a separate check, even where no paint is visible.
    return dict(trip=scale(a[-1,7]),dual=metres(parts_mask),steady=metres(hold),transition=metres(change),
         approach=metres(inside),visible=metres(verify),unknown=metres(hold&~present),
         outside=metres(wrong),samples=int(verify.sum()),crossed=int(wrong.sum()),body=stats(outer[verify]),
         uncoveredCruise=metres(hold&(np.min(lat,axis=0)<5.05)),
         lateral=stats(lat[0,hold]),examples=[scale(progress[j])for j in np.flatnonzero(wrong)[:8]])

def test(i,stop,n,label):
    with road_nav()as nav:
        axis,survey,segments=observe(i,nav)
        ref=trim(axis,stop)
        parts=timed_sections(segments,ref.total)
        guide=path(nav,ref,parts)
        marks=target_stations(guide,n,83129+i)
        trace,summary=fit(nav,ref,guide,marks)
        last=trace[-1]
        summary.update(bearing=scale(math.degrees(angle(last[4]-ref.heading(ref.total)))),goal=scale(xy(last[1:4],guide.p[-1])))
        audit=inspect(trace,ref,parts,survey)
        run=save_run(label,summary,trace,guide.p,dict(widthFromAxis='variable',road=plain(ref.p),
            sections=parts,survey=i,measured=audit))
        write(RUNS/(label+'-axis.json'),dict(**axis_score(ref,np.array(trace)),trace=run['trace']))
        print(i,summary['result'],summary['distance'],len(summary['visits']),summary['goal'],audit,flush=True)
        return run

if __name__=='__main__':
    test(1,1540.,10,'outer-city')
    test(0,1021.,4,'outer-long')
