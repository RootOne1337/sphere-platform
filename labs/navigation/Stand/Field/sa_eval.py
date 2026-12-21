"""Only after a run: compare the independent observations to the engine samples held out of control."""
from Field.sa_seat import *
from Field.sa_vision import pedal_center

def assess(p):
    rows=p['rows'];acc=[r for r in rows if r['accepted']]
    s=np.array([r for r in p['skeleton']if r[0]>=0])
    if not acc or len(s)<25 or min(np.diff(s[:,0]))<0:raise ValueError('Bad observation timestamps')
    t=np.array([r['t']for r in acc]);pos=np.array([r['pose'][:2]for r in acc])
    ref=np.stack([np.interp(t,s[:,0],q)for q in s[:,2:4].T],axis=1)
    seed=p['seed'];first=pedal_center(np.array(seed['pose'][:3]),seed['pose'][3])
    goals=p['path']
    end=xy(goals[-1],s[-1,2:4])
    valid=bool(s[:,12].all()and not s[:,11].any())
    arrived=bool(p['reason']=='arrived'and end<1.6 and valid and p['status'][0]==9 and not p['status'][4])
    errors=np.linalg.norm(pos-ref,axis=1)
    return dict(light=p['light'],arrived=arrived,reason=p['reason'],routeMetres=scale(length(goals)),goalDistance=scale(end),
                travelMetres=scale(np.linalg.norm(np.diff(s[:,2:4],axis=0),axis=1).sum()),duration=p['elapsed'],
                mounted=valid,observations=len(s),initialError=scale(xy(first,s[0,2:4])),indexSeconds=seed['load'],
                firstImageSeconds=seed['fromFirstFrame'],inliers=seed['inliers'],landmarks=seed['landmarks'],
                good=len(t),samples=len(rows),trackError=stats(errors),lateral=stats([r['lateral']for r in acc]),
                gap=stats(np.diff(t)),processing=stats([r['duration']for r in rows]),wide=sum(r['wide']for r in rows),
                reinit=sum('reseed'in r for r in rows),recoveries=sum('recovery'in r or 'stillRecovery'in r for r in rows),
                keys=len(p['keys']),starts=sum(k=='w' and down==1 for t,k,down in p['keys']))

def evaluate(batch,names,write_summary=True):
    runs=[]
    for name in names:
        path=NATIVE/(name+'.json')
        result=assess(read(path))
        result.update(id=name,trace=digest(path))
        clip=NATIVE/(name+'.webm')
        if clip.exists():result.update(capture=film(clip))
        runs.append(result)
    summary=dict(batch=batch,inputs='visual stream plus a supplied route, 896x504 samples from a 1920x1080 canvas',
        limits='Known course, one initial image, physical offline engine. No blind global or live Android guarantee. Camera and observer time aligned by host timestamps.',
        count=len(runs),finished=sum(r['arrived']for r in runs),good=sum(r['good']for r in runs),
        samples=sum(r['samples']for r in runs),runs=runs)
    if write_summary:save('sa-'+batch,summary)
    print(batch,summary['finished'],len(runs),summary['good'],summary['samples'])
    for r in runs:print(r['id'],r['reason'],r['travelMetres'],r['firstImageSeconds'],r['goalDistance'],r['trackError']['p95'],r['lateral']['max'],r['starts'])
    return summary

if __name__=='__main__':
    evaluate('controls',['pilot-a','pilot-b','pilot-b-22-8','pilot-c-8-9','pilot-c-22-8'])
    evaluate('weather',['pilot-d-12-1','pilot-d-8-9','pilot-d-22-8'])
