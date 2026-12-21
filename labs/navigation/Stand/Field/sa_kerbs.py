"""Survey places to park on the supplied road geometry before computing any trips.
Pair sites by straight-line distance independently of connectivity or planning success.
"""
from Field.sa_roads import *
from Field.walknet import walking_mesh,pavement
from Field.sa_dispatch import right,link,surface_height,support
from Field.sa_pavement import type_at
from Field.sa_vision import bearing
from Field.sa_solids import volumes
from Field.sa_inputs import SOURCE_GAME
from contextlib import ExitStack
from collections import Counter
import re

MANIFEST=RESULTS/'summary-sa-kerbs.json'
def site(network,nav,surface,slot,along):
    a,b=network.edges[slot]
    pos=network.xyz[slot]+along*network.dir[slot]
    h=network.yaw[slot];side=right(h);direct=bearing(h)
    for width in (2.48,7.65):
        bx=pos+side*(width+1.28)
        level_bike=level(network.mesh,bx,.41)
        if level_bike is None:continue
        bike=bx.tolist();bike[2]=level_bike
        if volumes().blocked([bx-direct,bx+direct],width=.53,top=1.88):continue
        check=surface._measure((bx-1.6*direct).tolist(),(bx+1.6*direct).tolist(),samples=10)
        if check['bodyIntersections']or any(type_at(x)!='road'for x in check['profile']):continue
        for offset in (3.47,3.98,4.52,5.25,5.88,6.53):
            point=pos+side*(width+offset)
            try:
                walk=[surface_height(nav,point-direct*q)for q in (11.,2.3,0.)]
            except ValueError:continue
            if not support(surface,walk[0],walk[2])or not support(surface,walk[1],bike,road=True):continue
            return dict(start=walk[0],entry=walk[1],vehicle=bike,goal=walk[2],edge=[list(a),list(b)],
                        heading=scale(h),offset=width,sidewalk=offset)
    raise ValueError('Kerb has no continuous support')

def generate(size=168,seed=605147803):
    if MANIFEST.exists():raise FileExistsError(MANIFEST)
    random=np.random.default_rng(seed)
    dest=[];checked=0;sites=[];reasons=Counter()
    with road_nav() as mesh,walking_mesh()as nav,pavement(nav)as surface:
        network=Streets(mesh);volumes()
        order=random.permutation(np.flatnonzero(network.length>6.5))
        for t in order:
            origin=network.xyz[t]+network.dir[t]*network.length[t]*.75
            if sites and np.linalg.norm(np.array(sites)-origin[:2],axis=1).min()<105.:continue
            checked+=1
            if checked%500==0:print('checked',checked,len(dest),flush=True)
            try:q=site(network,nav,surface,t,.75*network.length[t])
            except ValueError as ex:reasons[str(ex)]+=1;continue
            q['id']=len(dest)
            dest.append(q)
            sites.append(origin[:2])
            if len(dest)==size:break
    print('sites',len(dest),'checked',checked,'declined',reasons.most_common(4),flush=True)
    if len(dest)<48:raise ValueError('Insufficient independent sites')
    routes=[]
    for i,src in enumerate(dest):
        d=np.array([xy(src['vehicle'],t['goal'])for t in dest])
        ids=np.flatnonzero((d>1025.)&(d<1800.))
        if not len(ids):continue
        j=int(random.choice(ids))
        routes.append(dict(pickup=i,goal=j,distance=scale(d[j])))
        if len(routes)==48:break
    if len(routes)!=48:raise ValueError('Insufficient pairs')
    write(MANIFEST,dict(seed=seed,revision=REV,checked=checked,locations=dest,plan=routes,
        limitations='Spatial development sample. Endpoints selected by feasible transfer geometry, paired by Euclidean distance only. Planning success is distinct from physical completion.'))

def manifest():
    data=read(MANIFEST)
    if data['revision']!=REV:raise ValueError('Map mismatch')
    return data['locations'],data['plan']

def inputs(k):
    sites,plans=manifest()
    if not 0<=k<len(plans):raise ValueError('Invalid trip id')
    plan=plans[k]
    q=sites[plan['pickup']];last=sites[plan['goal']]
    return q['start'],[r['vehicle']for r in sites],[last['goal']]

def fixture(k):
    sites,plans=manifest()
    if not 0<=k<len(plans):raise ValueError('Invalid fixture id')
    q=sites[plans[k]['pickup']]
    data=read(SOURCE_GAME/'sphere-route.json')
    bike=q['vehicle'];end=(np.array(bike)+bearing(q['heading'])*14.).tolist()
    tail=(np.asarray(end)+right(q['heading'])*3.).tolist()
    paths=[[q['start'],q['entry'],bike],[bike,end],[end,tail]]
    data.update(start=q['start'],vehicle=bike,end=tail)
    for row,p in zip(data['legs'],paths):row.update(path=p,length=length(p))
    return data

if __name__=='__main__':generate()
