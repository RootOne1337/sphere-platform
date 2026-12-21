"""Validate walkability between grid nodes, then invalidate small unsafe corridors and replan.
No preselected obstacle coordinates or archived trajectory samples enter the planner.
"""
from Field.trails import *
from Field.walknet import movement_step
from scipy.sparse import diags

def inspect_segment(arc,nav,surface,spacing=.37):
    ds=np.linspace(0.,arc.total,math.ceil(arc.total/spacing)+1)
    raw=[arc.at(v)for v in ds]
    risks=[]
    for i,(p,q)in enumerate(zip(raw,raw[1:])):
        record=surface._measure(p,q,samples=6)
        reason=None
        if not continuous_floor(record):reason='support'
        elif record['bodyIntersections']:reason='solid'
        elif any(surface_kind(sample)=='road'for sample in record['profile']):reason='road'
        else:
            movement=movement_step(nav,p,q[:2],'walk')
            if not movement['moved']or xy(movement['position'],q)>.021:reason='passage'
        if reason:risks.append((i,reason))
    return risks,np.array(raw)

def safe_plan(nav,surface,graph,targets,*,attempts=4):
    initial=graph.weights;blocked=np.zeros(len(graph.points),bool)
    plans=[];best=None
    try:
        for iteration in range(attempts):
            try:arc,marks=graph.plan(targets)
            except ValueError:break
            risks,raw=inspect_segment(arc,nav,surface)
            summary=dict(iteration=iteration,span=scale(arc.total),risks=dict(Counter(r for _,r in risks)),
                        blocked=int(blocked.sum()),examples=[raw[j].tolist()for j,_ in risks[:3]])
            plans.append(summary)
            if not risks:
                best=arc,marks
                break
            for j,reason in risks:
                margin=.96 if reason=='passage'else .77
                bad=np.array(graph.nearest.query_ball_point((raw[j]+raw[j+1])*.5,margin))
                if len(bad):blocked[bad]=True
            if blocked[graph.nearest.query(targets)[1]].any():break
            ok=diags((~blocked).astype('f'))
            graph.weights=(ok@initial@ok).tocsr()
            graph.weights.eliminate_zeros()
    finally:graph.weights=initial
    return best,plans

def diagnostic(indices):
    with walking_mesh()as nav,pavement(nav)as surface:
        for k in indices:
            _,n,_=next(row for row in SCENARIOS if row[0]==k)
            old=number(k,n);q=read(RUNS/f'{old}.json')
            graph=Paths(nav,surface,q['design']['center']);t=time.perf_counter()
            result,plans=safe_plan(nav,surface,graph,q['request'])
            print(k,scale(time.perf_counter()-t),bool(result),[(r['span'],r['risks'])for r in plans],flush=True)
            write(RUNS/f'replan-{k}.json',dict(trials=plans,routed=bool(result)))
            if result:
                guide,marks=result
                def create(a,b):
                    w=Walker(a,b);w.slide=True
                    return w
                trace,job=physical(nav,guide,marks,create)
                report=audit(surface,[r[1:4]for r in trace],stride=3)
                save_run('reroute-'+old,job,trace,guide.p,dict(surfaces=report,design=q['design'],request=q['request'],plans=plans))
                print('motion',k,job['result'],job['distance'],len(job['visits']),report['meters'],flush=True)
if __name__=='__main__':diagnostic(list(map(int,sys.argv[1:]))or [2,4,18,14])
