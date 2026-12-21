"""Walking by world coordinates, independent of the route used to set up the test."""
from Field import *
from Field.sa_long import network,prepared_graph,plan
from Field.sa_solids import volumes
from Field.sa_dispatch import support
from Field.sa_waypoints import candidate_runs,sequence
from Field.arc import Arc

def regions(points):
    p=np.asarray(points,'d')
    if p.ndim!=2 or p.shape[1]!=3 or not 2<=len(p)<=33 or not np.isfinite(p).all():
        raise ValueError('Expected the observed origin and up to 32 ordered destinations')
    span=np.ptp(p,axis=0)
    if np.any(span>[1036.,1036.,14.6]):raise ValueError('No single safe foot district covers all goals')
    # The catalog describes static sidewalks and plazas. It contains no visual
    # descriptors, source pictures, player positions or recorded itineraries.
    centres=[np.asarray(q['center'])for q in read(CACHE/'blocks.json')]
    anchor=(p.max(0)+p.min(0))*.5
    def contains(c):return np.all(np.abs(c-p)<[519.,519.,7.4])
    result=sorted((c for c in centres if contains(c)),key=lambda c:np.linalg.norm(c-anchor))
    for scale_xyz in ([64.,64.,4.],[1.,1.,.1]):
        c=np.rint(anchor/scale_xyz)*scale_xyz
        if contains(c) and not any(np.allclose(c,s)for s in result):
            result.append(c)
            break
    return [c.tolist() for c in result]

def direct(surface,points):
    for a,b in zip(points,points[1:]):
        if xy(a,b)>32. or not support(surface,a,b):return
        d=np.asarray(b)-a
        side=np.asarray([d[1],-d[0],0.])*.215/xy(a,b)
        for offset in (side,-side):
            if not support(surface,(a+offset).tolist(),(b+offset).tolist()):return
    line=Arc(points)
    volumes().require(line.samples(.32))
    return line,line.s

def solve(nav,surface,origin,goals,*,scene=None):
    before=time.perf_counter()
    request=[list(origin),*goals]
    centres=regions(request)
    if any(xy(a,b)<.8 for a,b in zip(request,request[1:])):
        raise ValueError('Cannot confirm two different visits within the 0.8 m walking resolution')
    short=direct(surface,request)
    # The initial pose may already straddle two materials. Allow the
    # solver to leave the kerb on a verified centreline without moving a goal.
    if not short and len(request)==2 and .8<=xy(*request)<=32.:
        a,b=request
        d=np.asarray(b)-a
        side=np.asarray([d[1],-d[0],0.])/xy(a,b)
        for shift in (-.38,.38,-.68,.68):
            c=(a+shift*side).tolist();e=(b+shift*side).tolist()
            projected=direct(surface,[c,e])
            if not projected:continue
            # Both endpoints stay within the 1.1 m graph snap tolerance.
            if support(surface,a,c)and support(surface,e,b):
                short=projected
                break
    if short:
        line,marks=short
        return line,marks,dict(time=scale(time.perf_counter()-before),length=scale(line.total),marks=marks,direct=True,
                           snap=[scale(xy(q,line.at(s)))for q,s in zip(request,marks,strict=True)])
    reasons=[]
    for centre in centres:
        try:
            graph,warm=network(nav,surface,centre)
            if len(graph.points)<2 or np.max(graph.nearest.query(request)[0])>1.10:raise ValueError('No nearby sidewalk at a waypoint')
            if scene is None:views=prepared_graph(graph)
            else:
                from Field.sa_walk_static import prepared
                views=prepared(graph,scene)
            line,marks,meta=plan(nav,surface,views,goals,list(origin))
            if len(marks)!=len(request):raise ValueError('Intermediate goal count changed')
            for mark,q in zip(marks,request,strict=True):
                if abs(line.at(mark)[2]-q[2])>.63:raise ValueError('Walking surface at another elevation')
            if np.any(np.diff(marks)<.8):raise ValueError('Duplicate walking visits')
            meta.update(centre=centre,warm=warm,contacts=views[2],totalSeconds=scale(time.perf_counter()-before))
            return line,marks,meta
        except ValueError as ex:reasons.append(str(ex)[:100])
    raise ValueError('No verified footpath. '+' / '.join(dict.fromkeys(reasons)))

def visits(samples,goals):
    if not len(samples)or not len(goals):return []
    actor=samples[:,2:5]
    progress=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(actor[:,:2],axis=0),axis=1))]
    groups=[]
    for goal in goals:
        delta=actor-goal
        dst=np.linalg.norm(delta[:,:2],axis=1)
        height=np.abs(delta[:,2]-.91)
        hit=(dst<=1.60)&(height<=.58)&(samples[:,11]==0)&(samples[:,12]==1)
        choices=[]
        for i in candidate_runs(hit,dst):
            rec=dict(seconds=scale(samples[i,0]),error=scale(dst[i]),vertical=scale(height[i]),metres=scale(progress[i]))
            choices.append((float(progress[i]),float(dst[i]),rec))
        groups.append(choices)
    return sequence(groups,start=-.8,gap=.8)

def complete(samples,goals,observed):
    if not len(samples)or not goals or len(observed)!=len(goals):return False
    return bool(xy(samples[-1,2:4],goals[-1])<=1.60 and abs(samples[-1,4]-.91-goals[-1][2])<=.58 and
        (samples[:,11]==0).all() and (samples[:,12]==1).all())
