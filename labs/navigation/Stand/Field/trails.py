"""One-way routes in widely separated districts. Keep all failures, including navigation stalls."""
from Field.walkgraph import *
from Field.pedestrian import run as physical
from Field import *
import traceback

SCENARIOS=[(1,10,'day'),(18,10,'mobile-slot'),(14,4,'night'),(2,6,'fog'),(22,3,'day'),(4,5,'mobile-slot')]
def number(district,n):return f'block-{district}-{n}'

def route(nav,surface,district,n,*,seed=20261220):
    choice=max((q for q in read(CACHE/'potential.json')if q['district']==district),key=lambda q:q['span'])
    graph=Paths(nav,surface,choice['center'])
    leg,_=graph.plan([choice['start'],choice['end']])
    # Exclude margin at dead ends. Intermediates are selected before the final route search.
    lo=5.;hi=leg.total-5.
    targets=np.array(target_stations(leg,n,seed+district))/leg.total*(hi-lo)+lo
    requested=[leg.at(q)for q in targets]
    arc,marks=graph.plan(requested)
    return arc,marks,requested,choice,graph

def plan(nav,surface,i,n):
    t=time.perf_counter()
    arc,marks,requested,c,_=route(nav,surface,i,n)
    planner=scale(time.perf_counter()-t)
    def walker(ref,goals):
        w=Walker(ref,goals);w.slide=True
        return w
    trace,summary=physical(nav,arc,marks,walker)
    audit_=audit(surface,[row[1:4]for row in trace],stride=3)
    name=number(i,n)
    print(name,summary['result'],summary['progress'],'/',round(arc.total),planner,audit_['meters'],flush=True)
    job=save_run(name,summary,trace,arc.p,dict(surfaces=audit_,request=requested,district=i,planTime=planner,design=c))
    return dict(id=name,trace=job['trace'],result=job['result'],meters=job['distance'],planned=job['plan'],
                surfaces=audit_['meters'],visited=len(job['visits']),marks=n)
def launch():
    outcome=[]
    with walking_mesh()as nav,pavement(nav)as surface:
        for i,n,_ in SCENARIOS:
            try:outcome.append(plan(nav,surface,i,n))
            except ValueError as ex:
                print(i,str(ex),flush=True)
                outcome.append(dict(id=number(i,n),error=str(ex)))
            write(RUNS/'walkgraph-check.json',outcome)
if __name__=='__main__':launch()
