"""A distance clock with two-foot support at rest and short steps when turning in place."""
from Field import *

STRIDE=1.382

def smooth(x):
    v=np.clip(x,0.,1.)
    return v*v*(3.-2*v)
def intervals(still):
    for i,j in np.flatnonzero(np.diff(np.r_[False,still,False].astype('i4'))).reshape(-1,2):
        if j-i>=5:yield int(i),int(j)
def gait_clock(t,speed,distance,heading):
    if np.any(np.diff(t)<=0)or np.any(np.diff(distance)<-1.e-6):raise ValueError('Non-monotone trace')
    ds=np.diff(distance,prepend=distance[0])
    yaw=np.diff(heading,prepend=heading[0])
    w=abs(np.gradient(heading,t))
    # A pivot in place still needs alternating contacts. Shorter effective
    # steps at walking speed keep footfalls locked to measured distance.
    radius=.21+.59*(1.-smooth(speed/1.2))
    base=np.cumsum(np.hypot(ds,radius*yaw))
    active=list(intervals((speed<.048)&(w<.16)))
    if not active:return base
    travel=base.copy();stops=[]
    for i,j in active:
        # Keep both feet near the centre of mass during braking and takeoff.
        # Reserve a final and an initial short step for the time at low speed.
        if i>0:travel+=.30*smooth((t-t[i]+.36)/.36)
        if j<len(t):travel+=.30*smooth((t-t[j-1])/.36)
        travel[i:j]=travel[(i+j-1)//2]
        stops.append((i+j-1)//2)
    result=travel.copy()
    first=stops[0];initial=STRIDE*(.25+.5*round(2.*(travel[first]/STRIDE-.25)))
    result[:first+1]+=initial-travel[first]
    last=first
    for i in stops[1:]:
        amount=travel[i]-travel[last]
        if amount<.006:result[last:i+1]=result[last]
        else:
            periods=max(1,round(amount/(STRIDE*.5)))
            result[last:i+1]=result[last]+(travel[last:i+1]-travel[last])*(periods*STRIDE*.5/amount)
        last=i
    result[last:]=result[last]+travel[last:]-travel[last]
    if np.min(np.diff(result))<-.00001:raise ValueError('Reverse stride')
    return np.maximum.accumulate(result)

def contacts(scene,pos,heading,clock,side):
    from Field.gait import directions,ground
    phase=clock/STRIDE+(.5 if side>0 else 0.)
    footfalls=np.arange(math.floor(phase[0])-1,math.ceil(phase[-1])+2,dtype=float)
    anchor=np.interp(footfalls,phase,np.arange(len(heading)))
    p=np.column_stack([np.interp(anchor,np.arange(len(heading)),c)for c in pos.T])
    h=np.interp(anchor,np.arange(len(heading)),heading)
    f,r=directions(h)
    p[:,:2]+=side*.105*r-.016*f
    p[:,2],valid=ground(scene,p)
    j=np.floor(phase).astype(int)-int(footfalls[0])
    swing=np.clip((phase%1-.269)/.462,0.,1.)
    u=smooth(swing)
    lift=np.sin(np.pi*swing)**1.55
    step=np.linalg.norm(p[j+1,:2]-p[j,:2],axis=1)
    rotation=abs(h[j+1]-h[j])
    size=np.clip(np.hypot(step/STRIDE,rotation*.32),.15,1.)
    point=p[j]+(p[j+1]-p[j])*u[:,None]
    # Swing out slightly during changes of bearing. Stance contacts stay fixed in world coordinates.
    _,right=directions(heading)
    point[:,:2]+=side*(.018+.046*np.minimum(rotation,1.))[:,None]*lift[:,None]*right
    point[:,2]+=.09+.122*lift*np.sqrt(size)
    yaw=h[j]+(h[j+1]-h[j])*u-.062*side
    roll=lift*(-.32+.54*(swing-.5))*size
    return np.c_[point,yaw,roll,swing],valid
