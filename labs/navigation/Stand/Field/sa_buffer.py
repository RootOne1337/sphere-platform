"""Widen only the sharp turns whose centre line is too close to the scooter."""
from Field.arc import Arc
from Field import *
from Field.sa_clearance import shape,passes,Axis
from Field.sa_solids import volumes
from scipy.ndimage import maximum_filter1d,gaussian_filter1d

def stations(streets,line,meta):
    nodes=[tuple(k)for k in meta['axis']['nodes']]
    ref,survey,_=streets.paint.trace(nodes,streets.v,streets.mesh)
    axis=Axis(ref);p=np.asarray(line.samples(.35))
    rows=[axis.audit(p[j:j+500,:2])for j in range(0,len(p),500)]
    lat=np.concatenate([q[0]for q in rows]);s=np.concatenate([q[1]for q in rows])
    u=survey['s'];ix=np.clip(np.rint((s-u[0])/(u[1]-u[0])).astype(int),0,len(u)-1)
    known=survey['centerKnown'][ix]
    clearance=np.where(known,lat-np.maximum(0.,survey['axis'][ix]),lat)
    return p,clearance,lat

def offset(p,c,line,target,radius):
    s=np.linspace(0,line.total,len(p));step=s[1]
    # Keep the direction of the displacement smooth, even through neighbouring S bends.
    side=np.gradient(p,axis=0)[:,[1,0,2]]*np.array([1.,-1.,0.])
    side/=np.linalg.norm(side[:,:2],axis=1)[:,None].clip(.0001)
    d=np.clip(target-c,0.,1.45)*(c<1.44)
    taper=np.clip(np.minimum(s-6.,line.total-s-6.)/4.,0.,1.)
    shift=maximum_filter1d(d,size=1+int(radius*2./step))
    q=p+gaussian_filter1d(shift[:,None]*side,radius/step,axis=0)*taper[:,None]
    return Arc(q),float(np.linalg.norm(q[:,:2]-p[:,:2],axis=1).max())

def improve(streets,line,meta,via=()):
    start=time.perf_counter()
    before=meta['clearance']
    if not passes(before):raise ValueError('Unsafe source proposal')
    p,c,_=stations(streets,line,meta)
    info=dict(applied=False,initial=scale(c.min()))
    meta['reserve']=info
    if c.min()<1.44:
        # Keep the far edge and level of the road valid. Do not shift a whole
        # straight by the amount needed at one apex.
        choices=([(2.2,3.8)]if c.min()<.97 else [])+[(1.6,3.7),(1.45,3.6)]
        for target,radius in choices:
            guess,move=offset(p,c,line,target,radius)
            if volumes().blocked(guess.p,width=.49,bottom=.18):continue
            checks=[]
            for point in via:
                last=checks[-1]if checks else 0.
                d,s,_=guess.project(point,near=last,back=0.,ahead=guess.total)
                if d>1.55 or s-last<2. or abs(point[2]-guess.at(s)[2])>.95:break
                checks.append(s)
            if len(checks)!=len(via):continue
            data=shape(streets,guess,meta)
            if not passes(data)or data['minimum']<before['minimum']+.10:continue
            if data['wobble']>before['wobble']+1. or data['turns']['maxDeg']>before['turns']['maxDeg']+3:continue
            final=float(stations(streets,guess,meta)[1].min())
            if final<c.min()+.10:continue
            info.update(applied=True,final=scale(final),radius=radius,target=target,shift=scale(move),checks=checks)
            meta.update(preReserve=before,clearance=data)
            line=guess
            break
    info['seconds']=scale(time.perf_counter()-start)
    return line
