"""Width estimates from the road mesh and metre-wise reflectance profiles.
A hole in the mask is unknown. A painted boundary is never inferred from navigation width alone.
"""
from Field.markings import *
from scipy.ndimage import uniform_filter1d
from Field.axis_audit import Axis
from Field.finish import fit

def breaks(arc,threshold=29.):
    raw=np.unwrap([longitude(x,y)for x,y in zip(arc.p,arc.p[1:])])
    change=np.degrees(np.diff(raw))
    return [(0.,0.)]+[(float(arc.s[j]),float(v))for j,v in enumerate(change,1)if abs(v)>=threshold]+[(arc.total,0.)]

def detect(arc,src,mesh):
    a=src['light'].astype('f')
    dz=src['dz']
    x=src['dx'];s=src['s']
    if not np.allclose(x,AXIS):raise ValueError('Survey spacing changed')
    score=gaussian_filter1d((a-median_filter(a,(1,21))-11).clip(0,100),.9,axis=1)
    score[abs(dz-dz[:,280:281])>31]=0
    score=uniform_filter1d(score,13,axis=0,mode='nearest')
    def find(guess,r):
        part=abs(x-guess)<r
        q=score[:,part]
        loc=q.argmax(1);peak=q.max(1)
        return x[part][loc],peak
    center,h0=find(0.,1.05);mid,h1=find(5.1,1.05);right,h2=find(10.2,1.12)
    visible=(h1>=3.3)&(h2>=3.3)&(abs(right-mid-5.1)<.47)&(abs(2*mid-right)<.62)
    full=visible&(h0>=3.)&(abs(mid-center-5.1)<.47)
    normal=np.asarray([arc.heading(t,1.2)for t in s])
    pos=np.array([arc.at(k)for k in s])
    u=np.c_[np.sin(normal),-np.cos(normal),np.zeros(len(s))]
    def good(offset):
        return np.array([level(mesh,r+b*offset)is not None for r,b in zip(pos,u)])
    ground=good(7.)&good(8.35)
    return dict(s=s,axis=center,middle=mid,edge=right,visible=visible,full=full,ground=ground,middleKnown=h1>=3.3,
            outerKnown=h2>=3.3,centerKnown=h0>=3.,strength=h2)

def characterize(arc,survey):
    b=breaks(arc);s=survey['s'];report=[]
    for (lo,left),(hi,right)in zip(b,b[1:]):
        margin=min(13.,.18*(hi-lo))
        use=(s>=lo+margin)&(s<=hi-margin)
        out=dict(start=scale(lo),end=scale(hi),entry=scale(left),exit=scale(right))
        for k in ('ground','full','visible','outerKnown','middleKnown','centerKnown'):
            out[k]=scale(survey[k][use].mean())if use.any()else 0.
        dual=out['ground']>=.90 and out['visible']>=.25 and out['full']>=.12
        if dual:
            mask=use&survey['visible']
            offset=float(np.median((survey['middle'][mask]+survey['edge'][mask])/2))
        else:offset=2.48
        out.update(dual=dual,offset=scale(offset))
        report.append(out)
    return report

def observe(road,mesh):
    data=np.load(source(road))
    if str(data['revision'])!=REV:raise ValueError('Stale paint profile')
    ref=Arc(data['arc']);survey=detect(ref,data,mesh)
    summary=characterize(ref,survey)
    return ref,survey,summary

def check_all():
    refs={}
    with road_nav()as mesh:
        for i in sorted(int(f.stem.split('-')[-1])for f in CACHE.glob('marking-*.npz')):
            ref,data,rows=observe(i,mesh)
            dual=sum(r['end']-r['start']for r in rows if r['dual'])
            print(i,round(ref.total),len(rows)-1,round(dual),flush=True)
            refs[i]=dict(source=digest(source(i)),sections=rows,measured=scale(dual),samples=len(data['s']),length=scale(ref.total))
    write(CACHE/'sections.json',refs)
    save('sections',dict(revision=REV,routes=len(refs),hash=digest(CACHE/'sections.json'),
            metresWithRepetitions=scale(sum(r['length']for r in refs.values())),rows=sum(r['samples']for r in refs.values()),
            evidenceBytes=sum(source(i).stat().st_size for i in refs),dual=scale(sum(r['measured']for r in refs.values()))))
if __name__=='__main__':check_all()
