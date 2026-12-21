"""Distance-locked foot contacts and a damped observer camera. Logged pose remains untouched."""
from Field import *
from scipy.ndimage import gaussian_filter1d,minimum_filter1d
from map_view import sc

def filt(a,sigma):
    return gaussian_filter1d(a,sigma,axis=0,mode='nearest')

def directions(yaw):
    f=np.c_[np.cos(yaw),np.sin(yaw)]
    return f,f[:,::-1]*[1,-1]

def ground(scene,xyz):
    org=np.array(xyz,dtype='f',copy=True)
    org[:,2]+=.46
    v=np.zeros_like(org);v[:,2]=-1
    _,dist=scene.sample(org,v)
    h=org[:,2]-dist
    ok=(dist>.04)&(dist<.95)
    return np.where(ok,h,xyz[:,2]),ok

def clip_camera(scene,target,cam):
    # Sweep five rays. Tighten before an obstacle and relax only after it has passed.
    delta=cam-target
    gap=np.linalg.norm(delta,axis=1)
    dirs=delta/gap[:,None]
    horizontal=np.c_[dirs[:,1],-dirs[:,0],np.zeros(len(cam))]
    free=gap.copy()
    for sx,sz in [(0,0),(-.21,-.13),(.21,-.13),(-.21,.13),(.21,.13)]:
        rays=delta+sx*horizontal+[0,0,sz]
        length=np.linalg.norm(rays,axis=1)
        _,dist=scene.sample(target.astype('f'),(rays/length[:,None]).astype('f'))
        free=np.minimum(free,np.where(dist>.12,np.maximum(.52,dist-.27),gap))
    limit=minimum_filter1d(free,size=9,mode='nearest')
    for j in range(len(free)-2,-1,-1):limit[j]=min(limit[j],limit[j+1]+.095)
    for j in range(1,len(free)):limit[j]=min(limit[j],limit[j-1]+.045)
    reach=np.minimum(free,filt(limit,3.8))
    return target+dirs*reach[:,None],reach

def feet(scene,p,yaw,dist,side):
    f,r=directions(yaw)
    # A sole is planted at one world point throughout stance. Only swing moves that point.
    stride=1.382
    phase=dist/stride+(.5 if side>0 else 0.)
    contact=np.arange(math.floor(phase[0])-1,math.ceil(phase[-1])+2,dtype=float)
    anchor=np.interp(contact,phase,np.arange(len(yaw))).round().astype(int)
    q=p[anchor].copy()
    q[:,:2]+=side*.105*r[anchor]-.016*f[anchor]
    q[:,2],mask=ground(scene,q)
    heads=yaw[anchor]-.062*side
    j=np.floor(phase).astype(int)-int(contact[0])
    swing=np.clip((phase%1-.269)/.462,0,1)
    u=swing**2*(3.-2*swing)
    lift=np.sin(np.pi*swing)**1.55
    out=q[j]*(1-u[:,None])+q[j+1]*u[:,None]
    out[:,2]+=.09+.125*lift
    h=heads[j]*(1-u)+heads[j+1]*u
    roll=lift*(-.32+.54*(swing-.5))
    return np.c_[out,h,roll,swing],mask

def prepare(a,mode='walk',camera='follow',*,settle=False):
    ride=mode=='bike'
    p=a[:,1:4].copy()
    if np.ptp(p[:,:2],axis=0).max()>245:raise ValueError('Limit any single clip to 245 m')
    x,y=p[:,:2].T
    scene=sc.Scene((x.min()-5,x.max()+5,y.min()-5,y.max()+5),REV,texture_limit=256)
    yaw=np.unwrap(a[:,4]);speed=a[:,5]
    distance=a[:,7]-a[0,7];t=a[:,0]
    p[:,2],floor=ground(scene,p)
    p[:,:2]=filt(p[:,:2],.80)
    heading=filt(yaw,1.15)
    forward,right=directions(heading)
    phase=distance+.185*np.cumsum(abs(np.diff(yaw,prepend=yaw[0])))
    if ride:
        contacts=[]
        axle=[]
        for ext in [-.67357,.6752]:
            target=p.copy();target[:,:2]+=forward*ext
            z,good=ground(scene,target);floor&=good
            axle.append(z)
        grade=filt(np.arctan2(axle[1]-axle[0],1.34877),2.1)
        p[:,2]=filt((axle[0]+axle[1])*.5,2.1)
        lean=filt(a[:,11],2.2);steer=a[:,10]
    else:
        p[:,2]=filt(p[:,2],2.7)
        if settle:
            from Field.stance import gait_clock,contacts as planted
            phase=gait_clock(t,speed,distance,heading)
            contacts=[planted(scene,p,heading,phase,s)[0]for s in (-1,1)]
        else:contacts=[feet(scene,p,heading,phase,s)[0]for s in (-1,1)]
        grade=lean=steer=np.zeros(len(t))
    # Camera has its own heading and vertical suspension; stride oscillation stays on the actor.
    path=filt(p,3.1 if ride else 4.6)
    if settle and not ride:
        # A reversal takes several planted steps. Let the observer pan over the turn,
        # without directly following each short change in the actor's heading.
        follow=filt(yaw,26.)
    else:follow=filt(yaw,6.4 if ride else 8.5)
    sample=np.arange(len(t))
    delayed=np.interp(sample-(4.8 if ride else 2.4),sample,follow)
    if camera=='quarter':delayed-=.62
    if camera=='profile':delayed+=1.36
    f,r=directions(delayed)
    aim=path.copy();aim[:,2]+=1.03 if ride else .98
    reach=4.48 if ride else 3.13
    cam=path.copy()
    cam[:,:2]+=-reach*f+r*(.84 if ride else .68)
    cam[:,2]+=1.78 if ride else 1.43
    cam,clear=clip_camera(scene,aim,cam)
    aim[:,:2]+=f*(1.55 if ride else .6)+r*(.43 if ride else .32)
    drift=[]
    for feet_ in contacts:
        still=np.isin(feet_[:,5],[0.,1.])
        drift.extend(np.linalg.norm(np.diff(feet_[:,:3],axis=0),axis=1)[still[1:]&still[:-1]].tolist())
    info=dict(floor=round(float(floor.mean()),5),minimumBoom=scale(clear.min()),medianBoom=scale(np.median(clear)),
              maxContactDrift=scale(max(drift,default=0)),elapsed=scale(t[-1]-t[0]),meters=scale(distance[-1]))
    rows=[]
    for i,stamp in enumerate(t):
        rows.append(dict(time=float(stamp),pos=p[i].tolist(),heading=float(heading[i]),v=float(speed[i]),s=float(distance[i]),
                  roll=float(lean[i]),steer=float(steer[i]),slope=float(grade[i]),turn=float(a[i,6]),
                  phase=float(phase[i]*math.tau/1.382),feet=[v[i].tolist()for v in contacts],
                  camera=cam[i].tolist(),aim=aim[i].tolist(),goal=int(a[i,9]),progress=float(a[i,7])))
    return rows,info
def clip(name,at,seconds,cam='follow',*,settle=False):
    if not name.replace('-','').isalnum():raise ValueError(name)
    data=read(RUNS/(name+'.json'));path=RUNS/(name+'.npz')
    if digest(path)!=data['trace']['sha256']:raise ValueError('Invalid trace')
    trace=np.load(path)['pose']
    if np.max(abs(np.diff(trace[:,0])-1/30))>1.e-6:raise ValueError('Use native 30 Hz traces')
    a=int(round(at*30));b=a+int(round(seconds*30))
    if a<0 or b>len(trace):raise ValueError('Outside trace')
    mode='bike'if trace.shape[1]>=17 and 'road'in data else 'walk'
    lo=max(0,a-55);hi=min(len(trace),b+55)
    rows,stats_=prepare(trace[lo:hi],mode,cam,settle=settle)
    rows=rows[a-lo:b-lo]
    stats_.update(name=name,start=at,frames=len(rows),seconds=seconds,mode=mode,camera=cam,
                  traveled=scale(rows[-1]['s']-rows[0]['s']),trace=data['trace']['sha256'])
    return rows,stats_
if __name__=='__main__':
    for name,start,t in [('quarter-material',46,12),('dock-0',246,12),('outer-north',0,12)]:
        frames,meta=clip(name,start,t)
        print(name,meta,flush=True)
        write(CACHE/(name+'-frames.json'),dict(frames=frames,meta=meta))
