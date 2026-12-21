"""Preflight the two sides of the route, then choose a centered line inside the walk surface."""
from Field.pedestrian import *
from scipy.ndimage import gaussian_filter1d
from scripts.pilot.world_map_lab.serve_world_navmesh import movement_step

def centered(nav,arc,goals,step=.52):
    n=math.ceil(arc.total/step)
    d=np.linspace(0,arc.total,n+1)
    width=[];stations=[];normals=[]
    for s in d:
        p=arc.at(s);a=arc.heading(s,1.3)
        normal=(math.sin(a),-math.cos(a))
        stations.append(p);normals.append(normal)
        ext=[]
        for side in (-1,1):
            t=[p[i]+side*.9*normal[i] for i in range(2)]
            xy1=movement_step(nav,p,t,'walk')['position']
            distance=sum((xy1[i]-p[i])*normal[i]*side for i in range(2))
            ext.append(limit(distance,0,.9))
        width.append(ext)
    width=np.array(width)
    # Keep stops within their original positions. Pull away from mesh seams and support both feet.
    offset=(width[:,1]-width[:,0])*.48
    nearby=np.min(np.abs(d[:,None]-np.array(goals)),axis=1)
    offset=np.clip(gaussian_filter1d(offset,1.05),-width[:,0]*.78,width[:,1]*.78)*np.minimum(nearby/1.5,1.)
    pts=np.array(stations)
    pts[:,:2]+=offset[:,None]*np.array(normals)
    pts[:,:2]=gaussian_filter1d(pts[:,:2],.70,axis=0,mode='nearest')
    pts[0]=stations[0];pts[-1]=stations[-1]
    result=Arc(pts)
    return result,[float(np.interp(s,d,cumulative(pts))) for s in goals]

def boundary_risk(nav,p,yaw,reach):
    t=(p[0]+math.cos(yaw)*reach,p[1]+math.sin(yaw)*reach)
    landed=movement_step(nav,p,t,'walk')['position']
    return xy(landed,t)

class Reactive(Walker):
    """Short sweeps influence the walking direction only. Never copy a path coordinate to the body."""
    def __init__(self,nav,arc,goals):
        super().__init__(arc,goals)
        self.nav=nav;self.hold=0;self.avoid=0;self.choices=0
    def command(self,p,dt):
        v,w=super().command(p,dt)
        self.hold-=1
        if not v or abs(w)>1.95:
            self.avoid=0.;self.hold=0
            return v,w
        if self.hold<=0:
            self.hold=3
            forward=limit(.20+p.speed*.23,.2,.57)
            wished=p.yaw+.20*w
            blocked=boundary_risk(self.nav,p.xyz,wished,forward)>.018 or boundary_risk(self.nav,p.xyz,p.yaw,.07)>.005
            if blocked:
                self.choices+=1
                for delta in (.12,-.12,.28,-.28,.45,-.45,.65,-.65,.82,-.82,1.,-1.,1.35,-1.35,1.56,-1.56):
                    if boundary_risk(self.nav,p.xyz,wished+delta,forward)<.012 and boundary_risk(self.nav,p.xyz,wished+delta,.065)<.004:
                        self.avoid=delta
                        self.hold=5
                        break
                else:self.avoid=0.
            else:self.avoid=0.
        if self.avoid:
            w=limit(w+3.8*self.avoid,-2.25,2.25)
            v*=max(.15,1.-abs(self.avoid))
        return v,w

def test_case(nav,surface,label,mode,buildings):
    raw,goals,t=initial(nav,label)
    ts=time.perf_counter();arc,selected=centered(nav,raw,goals)
    assert max(xy(arc.at(s),raw.at(u)) for s,u in zip(selected,goals))<.35
    prep=time.perf_counter()-ts;ts=time.perf_counter()
    def control(arc,goals):
        agent=Reactive(nav,arc,goals) if mode in ('react','sweep') else Walker(arc,goals)
        agent.slide=mode in ('sweep','slide')
        return agent
    trace,r=run(nav,arc,selected,control)
    r.update(calculation=scale(time.perf_counter()-ts),planning=scale(t),prepare=scale(prep),sourcePlan=scale(raw.total),
             tallObjects65m=stats(buildings.query_ball_point(np.array(arc.samples(5))[:,:2],65.,return_length=True)))
    r['surfaces']=audit(surface,[row[1:4] for row in trace])
    for i,visit in enumerate(r['visits']):
        point=trace[int(round(visit[1]/DT))][1:4]
        visit_err=xy(point,raw.at(goals[i]))
        r.setdefault('goalErrors',[]).append(round(visit_err,4))
    print(mode,label,r['result'],r['distance'],r['progress'],r['plan'],len(r['visits']),r['deflections'],r['surfaces']['meters'],r['calculation'],flush=True)
    save_run(mode+'-'+label,r,trace,arc.p)
    return r
def main():
    buildings=landmarks()
    with walking_mesh()as nav,pavement(nav)as surface:
        for label in sys.argv[1:] or MODES:
            for mode in ('slide','sweep'):
                case=test_case(nav,surface,label,mode,buildings)
if __name__=='__main__':main()
