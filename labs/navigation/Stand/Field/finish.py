"""Solve the end pose with bounded steering. Do not substitute point distance for correct alignment."""
from Field.bike_line import *
from scipy.optimize import least_squares
from scipy.ndimage import map_coordinates,distance_transform_edt

def field(nav,points,spacing=.22):
    a=points.min(0);b=points.max(0)
    if b[2]-a[2]>1.2:raise ValueError('Terminal solver needs a single surface')
    low=a[:2]-3;high=b[:2]+3
    x,y=[np.arange(l,h,spacing)for l,h in zip(low,high)]
    free=np.array([[level(nav,[u,v,a[2]])is not None for u in x]for v in y])
    guarded=np.pad(free,1,constant_values=False)
    signed=(distance_transform_edt(guarded)[1:-1,1:-1]-distance_transform_edt(~free))*spacing
    def costs(p):
        return map_coordinates(signed,((p-low)/spacing)[:,::-1].T,order=1,mode='constant',cval=-2.)
    return costs

def terminal(nav,p,line,s,heading,ref):
    start=time.perf_counter()
    sub=80;controls=16
    f=np.linspace(0,1,sub+1)
    target=np.array([line.at(q)for q in np.linspace(s,line.total,sub+1)])
    span=line.total-s
    margin=field(nav,target)
    # A sampled centre line adds a clearance cost independent of the target geometry.
    from scipy.spatial import cKDTree
    divider=cKDTree(np.asarray([ref.at(u)for u in np.arange(ref.total,ref.total-35,-.1)])[:,:2])
    at=np.arange(controls+1)/controls
    tail=np.asarray(point(p.xyz,p.yaw,-REAR)[:2])
    def curve(w):
        h=np.interp((f[:-1]+f[1:])*.5,at,np.r_[p.steer,w[:-1]])
        ds=w[-1]/sub
        inc=ds*np.tan(h)/L
        yaw=p.yaw+np.r_[0,np.cumsum(inc)]
        m=yaw[:-1]+.5*inc
        rear=tail+np.vstack((np.zeros((1,2)),np.cumsum(np.column_stack([np.cos(m),np.sin(m)])*ds,axis=0)))
        v=np.column_stack([np.cos(yaw),np.sin(yaw)])
        xyz=rear+REAR*v
        return yaw,rear,xyz,rear+L*v
    def objective(w):
        yaw,back,center,front=curve(w)
        delta=center-target[:,:2]
        clearance=margin(np.concatenate((back,front,center)))
        separation=divider.query(np.vstack((back,front,center)))[0]
        rate=np.diff(np.r_[p.steer,w[:-1]])
        return np.r_[delta.ravel()*.48,110*delta[-1],105*angle(yaw[-1]-heading),
                     w[:-1]*.27,rate*2.7,np.diff(rate)*2.1,17*np.minimum(0.,clearance-.31),
                     4.5*np.minimum(0.,separation-1.11),15*np.maximum(0.,abs(rate)-.28),w[-1]-span]
    a=np.unwrap([line.heading(q,2.1)for q in np.linspace(s,line.total,controls+1)])
    theta=np.clip(np.arctan(L*np.gradient(a,span/controls)),-.5,.5)
    guess=np.r_[theta[1:],span]
    bound=np.full(controls,LIMIT-.013)
    result=least_squares(objective,guess,bounds=(np.r_[-bound,span*.78],np.r_[bound,span*1.17]),
                  max_nfev=44,ftol=1.e-6,gtol=1.e-6,xtol=1.e-6)
    w=result.x
    yaw,back,centers,front=curve(w)
    diag=dict(seconds=scale(time.perf_counter()-start),goal=scale(xy(centers[-1],target[-1])),
        angle=scale(math.degrees(angle(yaw[-1]-heading))),length=scale(w[-1]),samples=result.nfev,
        clearance=scale(min(margin(np.concatenate((back,front,centers))))),start=scale(s))
    return at*w[-1],np.r_[p.steer,w[:-1]],diag

def end_pilot(mesh,ref,line,span=17.):
    all_info=[]
    class EndPilot(Pilot):
        plan=None
        def command(self,p,dt):
            if self.plan is None:
                speed,steer=super().command(p,dt)
                if self.index!=len(self.marks)-1 or line.total-self.s>span:return speed,steer
                self.plan=terminal(mesh,p,line,self.s,ref.heading(ref.total,.75),ref)
                self.odometer=0.;self.prev=p
                all_info.append(self.plan[2])
                if self.plan[2]['goal']>.25 or abs(self.plan[2]['angle'])>5:
                    self.state='overshot';return 0.,0.
            def rear(q):return point(q.xyz,q.yaw,-REAR)
            self.odometer+=xy(rear(self.prev),rear(p));self.prev=p
            _,self.s,_=line.project(p.xyz,self.s,.6,3.)
            distances,steers,info=self.plan
            rem=distances[-1]-self.odometer
            want=np.interp(self.odometer+dt*p.speed,distances,steers)
            if rem<=.07 and p.speed<.16:
                self.state='stop'
                self.pause+=dt
                if self.pause>.9:self.state='arrived'
                return 0.,move(p.steer,0.,.5*dt)
            if rem<-.32:
                self.state='overshot'
                return 0.,0.
            vref=3.45
            for u,steer in zip(distances,steers):
                if u<self.odometer-1.:continue
                accel=math.sqrt(2.40*L/max(.05,abs(math.tan(steer))))
                vref=min(vref,math.sqrt(accel**2+4.4*max(u-self.odometer-1,0)))
            if rem<5:
                vref=min(vref,max(.15,math.sqrt(max(0,2*1.4*(rem-.02)))-.31))
            if rem<.065:vref=0.
            return vref,float(want)
    return EndPilot,all_info

def fit(mesh,ref,line,marks,span=17.,top=TOP):
    EndPilot,all_info=end_pilot(mesh,ref,line,span)
    trace,summary=trip(mesh,ref,line,marks,top,prove=True,factory=EndPilot)
    summary.update(solver=all_info)
    return trace,summary

def test(mesh,i):
    data=read(RUNS/f'adapt-{i}.json');ref=Arc(data['road'])
    line=adapt(mesh,offset_fillet(ref))
    trace,summary=fit(mesh,ref,line,data['stations'])
    last=trace[-1]
    summary['bearing']=scale(math.degrees(angle(last[4]-ref.heading(ref.total))))
    summary['goal']=scale(xy(last[1:4],line.p[-1]))
    print(i,summary['result'],summary['distance'],'error',summary['goal'],summary['bearing'],summary['solver'],'lat',summary['lat']['max'],flush=True)
    save_run('dock-'+str(i),summary,trace,line.p,dict(widthFromAxis=2.48,road=plain(ref.p)))
if __name__=='__main__':
    with road_nav() as mesh:
        for i in list(map(int,sys.argv[1:]))or[0]:test(mesh,i)
