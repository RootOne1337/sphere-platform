"""Paired physical braking input probes. No frame or observer value feeds a key event."""
from Field.sa_profile import scenario,preset,SOURCE_GAME
from Field.sa_trial import protocol,NATIVE
from Field.sa_vision import bearing
from Field.sa_dispatch import right
from Field.arc import Arc
from Field import *
import re

def ramp(trip,metres):
    summary=read(RESULTS/f'summary-sa-{trip}.json')
    src=NATIVE/f'{trip}.json'
    if summary['trace']!=digest(src):raise ValueError('Different route')
    # Only use the route plan, never the rider's observed motion.
    line=Arc(read(src)['path'])
    data=read(SOURCE_GAME/'sphere-route.json')
    bike=np.array(line.at(metres))
    h=line.heading(metres,1.8)
    start=bike-.4*bearing(h)-1.5*right(h)
    end=line.at(metres+57.)
    tail=(np.array(end)+right(line.heading(metres+57.))*3.).tolist()
    paths=[[start.tolist(),bike.tolist()],[line.at(metres+j)for j in range(58)],[end,tail]]
    data.update(start=start.tolist(),vehicle=bike.tolist(),end=tail)
    for row,p in zip(data['legs'],paths):row.update(path=p,length=length(p))
    return data

def attempt(name,hand,*,run=2540,metres=1016.,brake=175,coast=0):
    if not re.fullmatch('[a-z0-9-]+',name)or (NATIVE/f'{name}.json').exists():raise ValueError('Different trial name required')
    course=ramp('delivery-u',metres)
    setup=preset()[0];setup.update(scenario('ramp',course,15,1,traffic_test=True)[0])
    hold=['Space']if hand else []
    test=[(['f'],120),([],3380),(['w'],run)]
    if coast:test.append(([],coast))
    test.extend([(['s']+hold,brake),(hold,4250),([],2200)])
    protocol(name,test,False,setup,True)
    return review(name)

def review(name):
    p=NATIVE/f'{name}.json'
    d=read(p)
    s=np.asarray([u for u in d['skeleton']if u[11]==1])
    if not len(s):raise ValueError('Not mounted')
    keys=d['keys']
    first=next(k[0]for k in keys if k[1]=='w'and k[2])
    end=next(k[0]for k in keys if k[1]=='s'and not k[2])
    space=[k[0]for k in keys if k[1]=='Space']
    def pose(t):return np.array([np.interp(t,s[:,0],v)for v in s[:,2:5].T])
    a=pose(first);b=pose(end);c=pose(end+1.)
    e=pose((space[-1]if space else end+4.25)-.05)
    if s[0,0]>first or s[-1,0]<end+4.1:raise ValueError('Insufficient seated time')
    applied=next(k[0]for k in keys if k[1]=='s'and k[2])
    r=dict(id=name,hand=bool(space),trace=digest(p),keys=keys,distance=scale(xy(a,b)),heightAtStart=scale(a[2]),
           brakeSpeed=scale(xy(pose(applied),pose(applied-.25))*4.),
           rise=scale(b[2]-a[2]),drift=scale(xy(c,e)),heightDrift=scale(e[2]-c[2]),released=scale(xy(e,s[-1,2:5])),
           lastHeight=scale(s[-1,4]),duration=scale(s[-1,0]-s[0,0]))
    print('motion',r,flush=True)
    save('sa-'+name,r)
    return r
if __name__=='__main__':
    if len(sys.argv)==2:review(sys.argv[1])
    else:attempt(sys.argv[1],bool(int(sys.argv[2])),run=int(sys.argv[3]),brake=int(sys.argv[4]))
