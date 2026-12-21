"""Calibrate the recovered cylinder edges and grade physical stability after acquisition."""
from Field import *
from Field.sa_overlap import bearings
from Field.sa_wide import OPTICS
from Field.sa_sweep import packet
from Field.sa_session import NATIVE

def stability(name,planned):
    rows=np.asarray(read(NATIVE/f'{name}-truth.json')['skeleton'],'d')
    r=rows[rows[:,0]>=0.]
    if not len(r):raise ValueError('Missing reference')
    camera=r[:,13:16];shoe=r[:,2:5]
    xymax=float(np.linalg.norm(camera[:,:2]-camera[0,:2],axis=1).max())
    span=float(np.ptp(camera[:,2]))
    dz=float(np.median(shoe[:,2])-planned[2])
    return dict(vertical=scale(span),horizontal=scale(xymax),groundDelta=scale(dz),
                stable=bool(xymax<=.15 and span<=.12 and abs(dz)<2.))

def inspect_set(tag,config):
    saved=read(RESULTS/f'summary-sa-paired-{tag}.json')
    if not saved['siteResults']:raise ValueError('Grade first')
    cases=[]
    for group in range(4):
        for row in read(config(group))['plan']:
            name=row['id'];result=read(NATIVE/f'{name}-{tag}.json')['response']
            test=stability(name,row['start'])
            cases.append(dict(id=name,**test,attempts=len(result['attempts']),accepted=result['accepted']))
    return dict(source=digest(RESULTS/f'summary-sa-paired-{tag}.json'),observations=len(cases),cases=cases,
        unstable=[v['id']for v in cases if not v['stable']],
        limits='Post-grade diagnostic. Observer only. No requests removed and no simulator pose passed to search.')

def test():
    out=[]
    for name in ['pair-a-05','pair-a-08']+[f'pair-{c}-23' for c in 'abcd']:
        ims,times=packet(name)
        try:
            ids,angles,proof=bearings(ims,times,*OPTICS[1])
            assert ids[0]==0 and max(np.diff(angles))<.025 and len(ids)>15
            assert not name.endswith('23')and proof['lowerBand']
            out.append(dict(id=name,measured=True,**proof))
        except ValueError as ex:
            assert name.endswith('23')
            out.append(dict(id=name,measured=False,reason=str(ex)))
    ims,times=packet('pair-a-05')
    tests=[[ims[0]]*len(times),ims[::-1],ims[:9],ims[:4]+ims[:4]+ims[:4]]
    for frames in tests:
        try:bearings(frames,times[:len(frames)],*OPTICS[1])
        except ValueError:continue
        raise AssertionError('A still, a reversed turn or an incomplete panorama was accepted')
    print('PASS',sum(a['measured']for a in out),'recovered 4 stationary/incomplete controls rejected')
    return out

if __name__=='__main__':
    if len(sys.argv)>1:
        from Field.sa_four_climates import source
        tag=sys.argv[1]
        if not tag.isascii()or not tag.replace('-','').isalnum():raise ValueError(tag)
        save('sa-integrity-'+tag,inspect_set(tag,source))
    else:
        from Field.sa_crossover import configuration
        result=inspect_set('fast-dev-c',configuration)
        result.update(retrospective=test())
        print(result['unstable'])
        save('sa-integrity-fast-dev-c',result)
