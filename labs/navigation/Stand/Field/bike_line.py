"""Round directed lane intersections and confirm the footprint before the riding run."""
from Field.scooter import *
from scipy.ndimage import maximum_filter1d,minimum_filter1d
from Field.paint import report

def mark_point(d,a,y):
    # Project onto the fitted carriageway paint axes; no road-node counts enter the evaluation.
    return d['marks'][a]['x']+y*d['marks'][a]['slope']

def check_mark(trace,d,sign):
    right=np.array([math.sin(d['heading']),-math.cos(d['heading'])])
    forward=np.array([math.cos(d['heading']),math.sin(d['heading'])])
    a=np.asarray(trace)
    direction=np.column_stack((np.cos(a[:,4]),np.sin(a[:,4])))
    n=np.column_stack((direction[:,1],-direction[:,0]))
    assert np.min((direction@forward)*sign)>.65
    center=a[:,1:3]-d['origin'][:2]
    all_margins=[];points=0
    for axle in (-REAR,FRONT):
        for edge in (-HALF,HALF):
            corner=center+direction*axle+n*edge
            x=corner@right;y=corner@forward
            if y.min()<d['limit'][0]or y.max()>d['limit'][1]:raise ValueError('outside painted test')
            inner=mark_point(d,2+sign,y);outside=mark_point(d,2+2*sign,y)
            margin=np.minimum(sign*(x-inner),sign*(outside-x))
            all_margins.append(margin);points+=len(x)
    margins=np.min(all_margins,axis=0)
    return dict(samples=points,minClearance=scale(margins.min()),failures=int((margins<0).sum()),
                offLaneM=scale(np.diff(a[:,7],prepend=0.)[margins<0].sum()))

def straight(mesh,vertices,sign=1,control=False):
    data=report()
    keys=[(180,k) for k in range(106,96,-1)]
    ref=Arc([vertices[k]for k in keys[::sign]])
    width=2.48 if control else abs(sum(mark_point(data,2+j*sign,0.)for j in (1,2))*.5)
    line=lane(ref,width)
    stops=[0.,line.total]
    trace,summary=trip(mesh,ref,line,stops,prove=True)
    name=('inner-'if control else 'outer-')+('north'if sign>0 else 'south')
    extra=dict(paint=check_mark(trace,data,sign),widthFromAxis=width,road=plain(ref.p))
    print(name,summary['result'],summary['distance'],extra['paint'],flush=True)
    return save_run(name,summary,trace,line.p,extra)

def offset_fillet(ref,width=2.48,left_r=4.5,right_r=4.9):
    points=np.array(ref.p)
    diff=np.diff(points[:,:2],axis=0)
    d=np.linalg.norm(diff,axis=1)
    unit=diff/d[:,None]
    right=unit[:,::-1]*[1,-1]
    normal=(right[:-1]+right[1:])/(1+np.einsum('ij,ij->i',unit[:-1],unit[1:]))[:,None]
    base=points.copy()
    base[:,:2]+=np.vstack([right[0],normal,right[-1]])*width
    turn=np.diff(np.unwrap(np.arctan2(unit[:,1],unit[:,0])))
    # Plan a bounded tangent arc for each intersection and share short straights.
    lengths=np.linalg.norm(np.diff(base[:,:2],axis=0),axis=1)
    tangent=np.zeros(len(points))
    tangent[1:-1]=np.tan(np.abs(turn)*.5)*np.where(turn>0,left_r,right_r)
    for i,avail in enumerate(lengths):
        used=tangent[i]+tangent[i+1]
        if used>.94*avail:tangent[i:i+2]*=.94*avail/used
    out=[base[0]]
    for i,t in enumerate(turn,1):
        reach=tangent[i];u=unit[i-1]
        if abs(t)<.06 or reach<.05:
            out.append(base[i]);continue
        origin=base[i].copy()
        origin[:2]-=u*reach
        origin[2]+=reach*(base[i-1,2]-base[i,2])/lengths[i-1]
        z1=base[i,2]+reach*(base[i+1,2]-base[i,2])/lengths[i]
        radius=reach/math.tan(t*.5)
        for f in np.linspace(0,1,1+max(2,math.ceil(abs(t*radius)/.32))):
            a=f*t
            corner=origin.copy()
            corner[:2]+=radius*(u*math.sin(a)-right[i-1]*(1-math.cos(a)))
            corner[2]=origin[2]+f*(z1-origin[2])
            out.append(corner)
    out.append(base[-1])
    path=Arc(out)
    return Arc(gaussian_filter1d(np.asarray(path.samples(.38)),1.28,axis=0,mode='nearest'))

def adapt(nav,path):
    # Require support across a wider corridor than just the centre. Route preflight uses no feedback.
    x=np.linspace(0,path.total,1+math.ceil(path.total/.48))
    positions=np.array([path.at(s)for s in x])
    course=np.array([path.heading(s,1.3)for s in x])
    normal=np.column_stack([np.sin(course),-np.cos(course),np.zeros_like(x)])
    def supported(p,n,offset):
        return level(nav,p+n*offset) is not None
    a=np.zeros(len(x));b=np.zeros(len(x))
    for j,(p,n)in enumerate(zip(positions,normal)):
        for sign,arr in ((1,b),(-1,a)):
            if supported(p,n,sign*.84):arr[j]=sign*.84;continue
            for r in (.64,.42,.20,0.,-.25,-.5,-.75,-1.,-1.25,-1.5,-1.75):
                if supported(p,n,sign*r):
                    arr[j]=sign*r;break
            else:arr[j]=-2*sign
    lo=maximum_filter1d(a+.73,7)
    hi=minimum_filter1d(b-.73,7)
    # A missing side pushes the corridor inward. Never widen the driving surface.
    offset=np.where(lo>0,lo,np.minimum(hi,0))
    offset=gaussian_filter1d(offset,3.8)
    return Arc(positions+normal*offset[:,None])

def solve(nav,vertices,i,variant='adapt',n=10):
    ref=from_graph(vertices,i)
    line=offset_fillet(ref)
    if variant=='adapt':line=adapt(nav,line)
    if variant=='seam':line=lane(ref)
    marks=target_stations(line,n,422)
    trace,summary=trip(nav,ref,line,marks,prove=True)
    name=f'{variant}-{i}'
    print(name,summary['result'],summary['distance'],'/',summary['plan'],'marks',len(summary['visits']),
          'wrong',summary['offside'],'overlap',summary['axisOverlap'],'error',summary['maxErr'],
          'side',summary['right']['min'],'peak',summary['lat']['max'],'seams',len(summary['verifiedSeams']),flush=True)
    return save_run(name,summary,trace,line.p,dict(widthFromAxis=2.48,road=plain(ref.p)))

if __name__=='__main__':
    v,e,_=read_vehicle_paths()
    with road_nav() as mesh:
        if not sys.argv[1:]:
            for sign in (-1,1):
                for control in (True,False):straight(mesh,v,sign,control)
        for i in list(map(int,sys.argv[1:]))or[0,1,3,4,5,6]:
            for mode in ('fillet','adapt'):
                try:solve(mesh,v,i,mode)
                except ValueError as ex:print('unsupported',i,ex)
