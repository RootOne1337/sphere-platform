"""Choose an uninterrupted trail before moving. Require physical support but record missing material labels."""
from Field.corridor import *
from itertools import groupby

def segments(surface,arc):
    dist=np.linspace(0,arc.total,math.ceil(arc.total/.35)+1)
    def grade(u,v):
        row=surface._measure(arc.at(u),arc.at(v),samples=5)
        if row['bodyIntersections']:return 'obstacle'
        if not continuous_floor(row):return 'missing'
        if any(surface_kind(p)=='road'for p in row['profile']):return 'road'
        return 'supported'
    bands=[]
    for flag,rows in groupby(zip(dist,dist[1:]),key=lambda p:grade(*p)):
        a=list(rows)
        bands.append([flag,scale(a[0][0]),scale(a[-1][1])])
    return bands

def cut(line,low,high):
    return [line.at(low)]+[p for s,p in zip(line.s,line.p)if low<s<high]+[line.at(high)]

def trial(nav,surface,base,label,n,style,seed):
    print(label,n,style,flush=True)
    raw,limits,spent=initial(nav,label)
    start=time.perf_counter()
    arc,_=centered(nav,raw,limits)
    bands=segments(surface,arc)
    _,a,b=max((b for b in bands if b[0]=='supported'),key=lambda r:r[2]-r[1])
    print('windows',len(bands),'max',a,b,flush=True)
    points=cut(arc,a+1.5,b-1.5)
    guide=Arc(points)
    pivot=guide.total
    if style=='return':
        guide=Arc(points+points[-2::-1]);stops=target_stations(guide,n,seed)
        stops[n//2]=pivot
    else:stops=target_stations(guide,n,seed)
    setup=time.perf_counter()-start
    def agent(path,stops):
        obj=Walker(path,stops);obj.slide=True
        return obj
    start=time.perf_counter()
    trace,summary=run(nav,guide,stops,agent)
    summary.update(calculation=scale(time.perf_counter()-start),planning=scale(spent),prepare=scale(setup),
         region=label,style=style,window=[a,b],bands=bands,seed=seed,uniquePlan=scale(pivot),
         tallObjects65m=stats(base.query_ball_point(np.array(guide.samples(5))[:,:2],65.,return_length=True)))
    summary['surfaces']=audit(surface,[row[1:4]for row in trace],stride=3)
    print(summary['result'],len(summary['visits']),summary['distance'],summary['surfaces']['meters'],flush=True)
    save_run(f'open-{label}-{n}',summary,trace,guide.p)

if __name__=='__main__':
    base=landmarks()
    with walking_mesh()as nav,pavement(nav)as surface:
        for i,(tag,n,shape) in enumerate([('steppe',4,'return'),('lake',10,'through'),('steppe',10,'return')]):
            trial(nav,surface,base,tag,n,shape,733001+i)
