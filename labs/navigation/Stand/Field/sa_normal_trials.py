"""Re-evaluate late-stage proposals of completed studies, including false alternatives."""
from Field import *
from Field.sa_wide import raw_sweep,packet,NATIVE
from Field.sa_split_mesh import SplitRays
from Field.sa_normals import stable,verify
from contextlib import closing
import cv2,re

SETS=('single-range-a','single-factor-a','adapt-old-a','lean-new-a')

def replay(tag,scene,key):
    tr=read(NATIVE/f'{key}-{tag}.json')['response']['attempts']
    sw=None
    rows=[]
    for i,r in enumerate(tr):
        if r['accept']or not stable(r['test']):continue
        if sw is None:sw,cal=raw_sweep(*packet(key),1)
        if any(math.dist(q['start'],r['test']['eye'])<.14 and abs(angle(q['yaw']-r['test']['heading']))<.03 for q in rows):continue
        before=r['test']
        verify(scene,sw,r)
        diag=r.get('normalCheck',{})
        s=diag.get('seconds',0.)
        rows.append(dict(name=key,tag=tag,idx=i,start=before['eye'],yaw=before['heading'],accept=r['accept'],
             pose=r['test']['eye'],heading=r['test']['heading'],time=s,
             stage='pass'if r['accept']else 'veto'if not diag else 'fit'if not diag.get('refined') else 'support'if not diag.get('alternatives')else 'competitor'))
        print(key,i,s,rows[-1]['stage'],flush=True)
    return rows

def study(label):
    if not re.fullmatch('[a-z0-9-]+',label):raise ValueError(label)
    name='sa-normal-proposals-'+label
    if (RESULTS/f'summary-{name}.json').exists():raise FileExistsError(label)
    rows=[]
    studies={}
    with closing(SplitRays(threads=3))as scene:
        for tag in SETS:
            src=RESULTS/f'summary-sa-global-{tag}.json'
            studies[tag]=digest(src)
            for trial in read(src)['trials']:
                key=trial['id']
                if digest(NATIVE/f'{key}-{tag}.json')!=trial['decision']:raise ValueError('Different first response')
                rows.extend(replay(tag,scene,key))
    for r in rows:
        meta=read(NATIVE/(r['name']+'-truth.json'))
        if meta['source']!=digest(NATIVE/(r['name']+'-ring.npz')):raise ValueError('Different camera packet')
        truth=next(v for v in meta['skeleton']if v[0]>=0)
        error=xy(r['pose'],truth[13:16])
        diff=math.degrees(abs(angle(r['heading']-math.atan2(truth[17],truth[16]))))
        r.update(error=scale(error),degrees=scale(diff),valid=bool(error<=2 and diff<=5))
    counts=dict(proposals=len(rows),wrongInputs=sum(not r['valid']for r in rows),
                accepted=sum(r['accept']for r in rows),wrong=sum(r['accept']and not r['valid']for r in rows))
    print(counts)
    save(name,dict(studies=studies,method=digest(SOURCE/'sa_normals.py'),counts=counts,rows=rows,
        limits='Development only. Disputed stable proposals from completed studies, including alternative proposals in successful scans. The normal verifier is isolated from time limits. No change to prior first-pass results.'))

if __name__=='__main__':
    import psutil
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    cv2.setNumThreads(1)
    study(sys.argv[1])
