"""A rear-axle bicycle model. Rear tyre speed, body centre, lean and steering are separate."""
from Field.arc import *
from Field.lanes import *
from Field.walknet import movement_step
from scipy.ndimage import gaussian_filter1d, maximum_filter1d
from dataclasses import dataclass
BIKE=read(NET/'journey/vehicles.json')['faggio']
L=BIKE['wheelbase'];REAR=-BIKE['sockets']['wheel_rear'][1];FRONT=L-REAR
HALF=BIKE['size'][0]/2
DT=1/30
G=9.81
TOP=11.2
SLAT=3.0
LIMIT=.55

def point(p,h,d):
    return [p[0]+math.cos(h)*d,p[1]+math.sin(h)*d,p[2]]

def lane(ref,offset=2.48,spread=3.35):
    # Offset follows the right normal of directed movement. Smooth the centre before offset.
    s=np.linspace(0,ref.total,1+math.ceil(ref.total/.4));ds=s[1]
    raw=np.array([ref.at(t)for t in s])
    k=math.ceil(4*spread/ds)
    # Pad using tangents, so constant width and straight approaches extend through endpoints.
    pre=np.arange(k,0,-1).reshape(-1,1)*(raw[0]-raw[1])+raw[0]
    post=np.arange(1,k+1).reshape(-1,1)*(raw[-1]-raw[-2])+raw[-1]
    path=gaussian_filter1d(np.vstack((pre,raw,post)),spread/ds,axis=0)[k:-k]
    left=np.gradient(path[:,:2],axis=0)
    right=left[:,::-1]*[1,-1]/np.linalg.norm(left,axis=1)[:,None]
    path[:,:2]+=right*np.broadcast_to(offset,(len(s),))[:,None]
    path[:,:2]=gaussian_filter1d(path[:,:2],.70/ds,axis=0,mode='nearest')
    return Arc(path)

class Envelope:
    def __init__(self,line,marks,top=TOP):
        self.line=line;self.marks=marks
        x=self.s=np.linspace(0,line.total,1+math.ceil(line.total/.36));ds=x[1]
        yaw=np.unwrap([line.heading(s,1.3)for s in x])
        self.curve=np.gradient(yaw,ds)
        curv=maximum_filter1d(np.abs(self.curve),size=9)
        cap=np.minimum(top,np.sqrt(SLAT/np.maximum(curv,.002)))
        for goal in marks[1:]:
            cap[np.abs(x-goal)<.20]=0.
        for j in range(len(cap)-2,-1,-1):
            cap[j]=min(cap[j],math.sqrt(cap[j+1]**2+2*2.7*ds))
        self.v=cap
    def target(self,s):
        return float(np.interp(s,self.s,self.v))

class Pilot:
    def __init__(self,line,marks,top=TOP):
        self.line=line;self.marks=marks;self.s=0.;self.index=1
        self.vel=Envelope(line,marks,top)
        self.pause=0.;self.state='moving';self.rear=0.
    def command(self,p,dt):
        line=self.line;finish=self.marks[self.index]
        _,self.s,_=line.project(p.xyz,self.s,.6,3.)
        rem=finish-self.s;dist=xy(p.xyz,line.at(finish))
        if abs(rem)<.48 and dist<.66 and p.speed<.17:
            if self.pause==0.:self.state='stop'
            self.pause+=dt
            if self.pause>.9:
                if self.index==len(self.marks)-1:
                    self.state='arrived';return 0.,0.
                self.index+=1;self.pause=0.;self.state='restart'
            return 0.,0.
        self.state='moving'
        tail=point(p.xyz,p.yaw,-REAR)
        _,self.rear,_=line.project(tail,self.rear,.5,3.)
        look=limit(1.7+.45*p.speed,2.2,6.8)
        aim=min(line.total,self.rear+look)
        q=line.at(aim)
        if aim==line.total:q=point(q,line.heading(aim,1.0),self.rear+look-line.total)
        diff=angle(longitude(tail,q)-p.yaw)
        curvature=2*math.sin(diff)/max(.4,xy(tail,q))
        steer=limit(math.atan(L*curvature),-LIMIT,LIMIT)
        target=self.vel.target(self.s+.18*p.speed)
        if abs(self.s-self.marks[self.index-1])<3.:target=max(target,2.35)
        if rem<4.:
            target=min(3.2,math.sqrt(max(.0,2*1.95*(rem-.17))))
            if rem<.24:target=0.
        if rem<-.55: self.state='overshot';target=0.
        target=min(target,math.sqrt(3.65/max(.01,abs(curvature))))
        return target,steer

def wheel_contact(mesh,p,h):
    aft=level(mesh,point(p,h,-REAR))
    front=level(mesh,point(p,h,FRONT))
    if aft is None or front is None:return None
    return (front-aft)/L

def prove_segment(nav,origin,goal):
    """Resolve a rejected seam only when the reverse sweep and native path prove the same segment."""
    z=level(nav,goal,.26)
    if z is None:return
    end=[*goal[:2],z]
    rev=movement_step(nav,end,origin[:2],'drive')
    if not rev['moved'] or math.dist(rev['position'],origin)>.012:return
    route=nav.route(origin,end)
    if route['status']!='complete':return
    pts=route['path']
    if len(pts)<2 or math.dist(pts[0],origin)>.008 or math.dist(pts[-1],end)>.008:return
    ab=np.subtract(end,origin)
    r=np.subtract(pts,origin)
    t=(r@ab)/np.dot(ab,ab)
    if np.min(np.diff(t))<-.002 or np.linalg.norm(r-t[:,None]*ab,axis=1).max()>.012:return
    return pts[-1]

def predict(p,target,steer,grade=0.,dt=DT):
    # Soft speed control with a speed-dependent power bound. No instantaneous yaw changes.
    drag=.16+.0018*p.speed**2
    grade_acc=limit(grade,-.32,.32)*G
    desired=(target-p.speed)*4.3
    engine=limit(desired+drag+grade_acc,-6.8,4.10*max(0.,1.-p.speed/24))
    v=limit(p.speed+(engine-drag-grade_acc)*dt,0.,24.)
    if target==0 and v<.075:v=0.
    wheel=move(p.steer,steer,1.65*dt)
    roll=(v+p.speed)*.5
    rate=roll*math.tan(.5*(p.steer+wheel))/L
    bank=move(p.lean,math.atan2(rate*roll,G),1.8*dt)
    turn=rate*dt;h=angle(p.yaw+turn)
    tail=point(p.xyz,p.yaw,-REAR)
    next_tail=point(tail,p.yaw+.5*turn,roll*dt)
    dest=point(next_tail,h,REAR)
    return Pose(dest,h,v,rate,wheel,bank)

def apply_bike(nav,p,target,steer,grade,dt=DT,proofs=None):
    model=predict(p,target,steer,grade,dt)
    dest,h,v,rate,wheel,bank=model.xyz,model.yaw,model.speed,model.rot,model.steer,model.lean
    if abs(rate)>1.70 or abs(rate*(v+p.speed)*.5)>6.35:return None,'grip'
    xyz=p.xyz
    if xy(xyz,dest)>.0005:
        step=movement_step(nav,p.xyz,dest[:2],'drive')
        if not step['moved'] or xy(step['position'],dest)>.015:
            xyz=prove_segment(nav,p.xyz,dest) if proofs is not None else None
            if xyz is None:return None,'body'
            proofs.append([p.xyz,xyz])
        else:xyz=step['position']
    contact=wheel_contact(nav,xyz,h)
    if contact is None:return None,'wheel'
    if abs(contact)>.35:return None,'grade'
    return Pose(xyz,h,v,rate,wheel,bank),contact

def trip(nav,ref,line,stops,top=TOP,*,prove=False,factory=Pilot):
    pilot=factory(line,stops,top)
    proofs=[] if prove else None
    p=Pose(line.at(0),line.heading(0,.8))
    z=level(nav,p.xyz)
    if z is None:raise ValueError('unsupported origin')
    p.xyz[2]=z
    grade=wheel_contact(nav,p.xyz,p.yaw)
    if grade is None:raise ValueError('unsupported wheel')
    length=0.;near=0.
    trace=[];visits=[[0,0.,0.]];change=0;peak=0;reason='budget'
    for i in range(math.ceil((line.total/2.5+len(stops)*7+15)/DT)):
        now=DT*i
        target,steer=pilot.command(p,DT)
        if pilot.state=='stop'and len(visits)==pilot.index:
            visits.append([pilot.index,scale(now),scale(xy(p.xyz,line.at(stops[pilot.index])))])
        err,_,_=line.project(p.xyz,pilot.s,2.,2.)
        axis,near,side=ref.project(p.xyz,near,2.,12.)
        trace.append((now,*p.xyz,p.yaw,p.speed,p.rot,length,pilot.s,pilot.index,p.steer,p.lean,grade,side,near,err,target))
        if pilot.state in ('arrived','overshot'):
            reason=pilot.state;break
        q,result=apply_bike(nav,p,target,steer,grade,proofs=proofs)
        if q is None:reason=result;break
        length+=xy(p.xyz,q.xyz)
        p=q;grade=result
        if pilot.s>peak+.42:change=now;peak=pilot.s
        if now-change>5:reason='no_progress';break
    return trace,summary(ref,line,stops,trace,proofs,reason,visits)

def summary(ref,line,stops,trace,proofs,reason,visits):
    a=np.array(trace)
    junction=np.zeros(len(a),bool);turns=[]
    for j in range(1,len(ref.p)-1):
        turn=math.degrees(angle(longitude(ref.p[j],ref.p[j+1])-longitude(ref.p[j-1],ref.p[j])))
        if abs(turn)<30:continue
        region=abs(a[:,14]-ref.s[j])<9
        junction|=region
        if not region.any():continue
        part=a[region];v=part[:,5];steer=part[:,10]
        turns.append(dict(m=scale(ref.s[j]),deg=scale(turn),minSide=scale(part[:,13].min()),
                  peakLat=scale(max(abs(v*part[:,6]))),speed=scale(v.mean()),steer=scale(math.degrees(steer[np.argmax(abs(steer))]))))
    ds=np.diff(a[:,7],prepend=0.)
    wrong=a[:,13]<0;touch=a[:,13]<HALF
    result=dict(result=reason,time=scale(a[-1,0]),distance=scale(a[-1,7]),plan=scale(line.total),
         visits=visits,stations=stops,lastXYZ=list(a[-1,1:4]),turns=turns,width=scale(2*HALF),
         right=stats(a[:,13]),maxErr=scale(a[:,15].max()),p95Err=scale(np.quantile(a[:,15],.95)),
         offside=scale(ds[wrong].sum()),outsideJunction=scale(ds[wrong&~junction].sum()),
         axisOverlap=scale(ds[touch].sum()),axisOverlapOutsideJunction=scale(ds[touch&~junction].sum()),
         maxLean=scale(np.degrees(abs(a[:,11])).max()),maxSteer=scale(np.degrees(abs(a[:,10])).max()),
         lat=stats(np.abs(a[:,5]*a[:,6])),speed=stats(a[:,5]),pitch=stats(np.degrees(np.arctan(a[:,12]))))
    result['verifiedSeams']=proofs
    return result

def ride(mesh,name,ref,width=2.48,n=4,spread=3.35,top=TOP):
    line=lane(ref,width,spread)
    stops=target_stations(line,n,422)
    trace,summary=trip(mesh,ref,line,stops,top)
    print(name,summary['result'],summary['distance'],'/',summary['plan'],'marks',len(summary['visits']),
          'wrong',summary['offside'],'overlap',summary['axisOverlap'],'error',summary['maxErr'],
          'side',summary['right']['min'],'peak',summary['lat']['max'],flush=True)
    save_run(name,summary,trace,line.p,dict(widthFromAxis=width,road=plain(ref.p)))
    return summary

def from_graph(vertices,i):
    q=read(CACHE/'lane-design.json')[i]
    return Arc([vertices[tuple(k)]for k in q['ref']])

if __name__=='__main__':
    v,e,_=read_vehicle_paths()
    with road_nav() as mesh:
        for i in list(map(int,sys.argv[1:])) or [0,1,3,4,5,6]:
            try:ride(mesh,'bike-'+str(i),from_graph(v,i),n=10 if i==0 else 4)
            except ValueError as ex:print('unsupported',i,ex)
