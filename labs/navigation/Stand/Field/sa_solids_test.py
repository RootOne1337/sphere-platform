"""Audit previously published traces. Engine truth is confined to this reporting tool."""
from Field.sa_solids import *
from Field.sa_session import NATIVE
from Field.walknet import walking_mesh,pavement
from Field.sa_pavement import type_at
from Field.sa_regions import CONFIG

def test(volume):
    ground=read(CONFIG)['plan'][9]['start']
    center=np.asarray(ground)
    j=volume.lookup.index(('b003834',3932,16944))
    b=int(np.flatnonzero((volume.source==j)&(volume.index==0))[0])
    assert np.allclose(volume.frame[b],np.eye(3))
    low=volume.center[b]-volume.radius[b]
    high=volume.center[b]+volume.radius[b]
    assert np.all(low<center)and np.all(center<high)
    assert volume.blocked([center])and volume.blocked([center],width=0.)
    assert volume.blocked([center+[-18,0,0],center+[15,0,0]])
    assert not volume.blocked([center+[0,0,120],center+[5,0,120]])
    try:volume.blocked([[0.,math.nan,0.]])
    except ValueError:pass
    else:raise AssertionError('Invalid input accepted')
    with walking_mesh()as nav,pavement(nav)as surface:
        r=surface._measure(center,center+[.18,0.,0.],samples=6)
        floor=[type_at(s)for s in r['profile']]
    drift=read(RESULTS/'summary-diagnosis-native-c.json')['rows'][9]['driftZ']
    gaps=np.minimum(high-center,center-low)
    return dict(case='district-09',start=ground,low=np.round(low,5).tolist(),high=np.round(high,5).tolist(),
        impact=volume.audit([center]),distanceToSide=scale(min(gaps[:2])),floor=sorted(set(floor)),previous=int(r['bodyIntersections']),
        verticalDrift=drift)

def trials(version,cohorts):
    final=RESULTS/f'summary-sa-solids-{version}.json'
    if final.exists():raise FileExistsError(final)
    b=volumes();main=test(b)
    print(b.info,main,flush=True)
    survey=[]
    for group in cohorts:
        plan=RESULTS/('summary-sa-districts-'+group+'.json')
        rows=[]
        for r in read(plan)['plan']:
            q=b.audit([r['start']])
            if q['intersections']:rows.append(dict(id=r['id'],events=q))
        survey.append(dict(group=group,sha=digest(plan),tested=len(read(plan)['plan']),excluded=rows))
    routes=[]
    for name in ['journey-f','journey-i','delivery-c','delivery-i','delivery-l']:
        path=NATIVE/(name+'.json')
        if digest(path)!=read(RESULTS/f'summary-sa-{name}.json')['trace']:raise ValueError('Different route '+name)
        d=read(path)
        # Controlled body reference is above the floor. Apply the same pedestrian envelope
        # on all frames here to screen for paths through tall static barriers only.
        a=np.array([v[2:5]for v in d['skeleton']if v[0]>=0])
        a[:,2]-=1.
        audit=b.audit(a)
        print(name,len(a),audit['intersections'],flush=True)
        routes.append(dict(id=name,source=digest(path),samples=len(a),collision=audit))
    write(final,dict(map=b.info,example=main,cohorts=survey,routes=routes,
        limitations='Static oriented boxes only. Conservative envelope width .51 m between .30 and 1.71 m from an assumed floor 1 m below engine body reference. Other geometry, vehicle footprint, moving objects and traffic are not checked by this report.'))
    print('site blocks',[(q['group'],len(q['excluded']))for q in survey],flush=True)

if __name__=='__main__':trials(sys.argv[1],sys.argv[2:]or ['01','02'])
