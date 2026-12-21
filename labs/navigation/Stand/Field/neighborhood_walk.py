"""Check static tile reuse, then navigate using a measured start and the unchanged goal chain."""
from Field.detour import *
from Field.grid_memory import network,HeightTiles,metrics
from Field.viswalk import run_trial
from Field.terrain import Terrain,locate_3d

def plan_from_coordinates(nav,surface,center,points):
    t=time.perf_counter();graph,loaded=network(nav,surface,center)
    ready=time.perf_counter();tiles=HeightTiles()
    arc,marks,report=repair(nav,surface,graph,points,tiles=tiles)
    end=time.perf_counter()
    report.update(network=scale(ready-t),total=scale(end-t),fixedGraph=loaded,tilesComputed=tiles.loads,tilesRead=tiles.hits,
                  start=points[0],goals=points[1:],cells=len(graph.points),source='camera + destinations',
                  originError=scale(xy(points[0],arc.p[0])))
    for p,s in zip(points,marks):
        if xy(p,arc.at(s))>1.1:raise ValueError('Goal changed')
    return arc,marks,report

def mission(center,destinations):
    def plan(nav,estimate):
        with pavement(nav)as surface:
            return plan_from_coordinates(nav,surface,center,[estimate,*destinations])
    return plan
def preview(k,n,nav,surface):
    name=number(k,n);fixture=read(RUNS/f'{name}.json')
    passes=[]
    first=None
    for _ in range(2):
        arc,marks,report=plan_from_coordinates(nav,surface,fixture['design']['center'],fixture['request'])
        if first is None:first=arc
        elif not np.array_equal(arc.p,first.p):raise ValueError('Tile reuse changed geometry')
        passes.append(report)
        print(name,scale(arc.total),report['fixedGraph'],report['tilesComputed'],report['tilesRead'],report['total'],flush=True)
    def create(a,b):
        w=Walker(a,b);w.slide=True
        return w
    trace,summary=physical(nav,arc,marks,create)
    audit_=audit(surface,[row[1:4]for row in trace],stride=3)
    print(name,summary['result'],len(summary['visits']),summary['distance'],audit_['meters'],flush=True)
    save_run('tiles-'+name,summary,trace,arc.p,dict(surfaces=audit_,design=fixture['design'],request=fixture['request'],
             preflight=passes,storage=metrics()))
    inspect_feet('tiles-'+name)
def repeat(k,n,weather,bank):
    name=number(k,n);fixture=read(RUNS/f'{name}.json')
    create=mission(fixture['design']['center'],fixture['request'][1:])
    tag=f'live-{name}-{weather}'
    if (RUNS/(tag+'.json')).exists():raise FileExistsError(tag)
    run_trial(name,weather,tag,seed=7300+k,bank=bank,detector=locate_3d,planner=create)
    if (RUNS/(tag+'.npz')).exists():inspect_feet(tag)
if __name__=='__main__':
    args=[x for x in sys.argv[1:]if not x.startswith('--')]
    chosen=[next(v for v in SCENARIOS if v[0]==i)for i in list(map(int,args))or [4,18]]
    if '--visual' in sys.argv:
        bank=Terrain()
        for row in chosen:repeat(*row,bank)
    else:
        with walking_mesh()as nav,pavement(nav)as surface:
            for k,n,_ in chosen:preview(k,n,nav,surface)
