"""Oracle ceiling measured only after the first observed tests. This is not a search method.
The initial ray direction and physical camera centre are read from the offline evaluation log.
The purpose is to separate inability to prove the correct address from poor retrieval.
"""
from Field.sa_focus import *

def ceiling(scene,name,tag):
    dst=cache(tag,name).with_suffix('.json')
    if dst.exists():return read(dst)
    truth=read(NATIVE/f'{name}-truth.json')
    if digest(NATIVE/f'{name}-ring.npz')!=truth['source']:raise ValueError('Different source')
    row=next(s for s in truth['skeleton']if s[0]>=0)
    try:sw,_=raw_sweep(*packet(name),1)
    except ValueError as ex:return {'id':name,'invalid':str(ex)}
    heading=math.atan2(row[17],row[16])
    start=np.array([*row[13:16],heading,1.,0.])
    approach=prove(scene,sw,start)
    d=scene.sample(start[None,:3].copy(),np.array([[0,0,-1.]],'f'))[1][0]
    outcome=dict(id=name,query=truth['source'],oracle=True,predicted=approach,referenceHeight=scale(d),
        error=scale(xy(start,approach['test']['eye'])),headingError=scale(math.degrees(angle(heading-approach['test']['heading']))))
    write(dst,outcome)
    return outcome

if __name__=='__main__':
    cases=sys.argv[2:]or [f'district-{k:02d}'for k in range(24)]+[f'offset-{k:02d}'for k in range(14)]
    with closing(WorldRays())as world:
        for name in cases:
            r=ceiling(world,name,sys.argv[1])
            if r.get('invalid'):print(name,r['invalid'],flush=True);continue
            p=r['predicted'];q=p['test']['checks'][-1]or {}
            print(name,int(p['accept']),r['referenceHeight'],q.get('ratio'),q.get('residual'),q.get('inliers'),
                  p['context'].get('total'),r['error'],flush=True)
