"""Audit only. Find trusted visual matches near the measured trajectory after a straight camera exercise."""
from Field.sa_shuttle import *
from Field.sa_vision import valid,alignment
from Field.sa_bike import TILT
import psutil


def pose(scene,im,p,h):
    r=alignment(scene,im,p,h,TILT,336,field=OPTICS[1][0])
    if not valid(r)or np.linalg.norm(r['shift'][:3])>.58:return
    q=p+np.asarray(r['shift'][:3])
    az=angle(h+r['shift'][3])
    second=alignment(scene,im,q,az,TILT,416,field=OPTICS[1][0])
    if not valid(second,True)or second['sectors']<3 or np.linalg.norm(second['shift'][:3])>.07:return
    return q+np.asarray(second['shift'][:3]),second['ratio']


def main(name):
    p=psutil.Process()
    p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    p.cpu_affinity(p.cpu_affinity()[-4:])
    cv2.setNumThreads(1)
    data=read(NATIVE/f'{name}-sample.json')
    s=np.asarray(read(NATIVE/f'{name}-observer.json')['skeleton'])
    s=s[(s[:,11]==1)&(s[:,12]==1)]
    clock=s[:,0]
    line=Arc(data['path'])
    stamps=data['stamps']
    zero=data['zero']
    got=[]
    with closing(local(line,threads=3))as scene,np.load(NATIVE/f'{name}-sample.npz')as images:
        for i,row in enumerate(stamps):
            t=row['stamp']-zero
            if t<.6 or t>6.90:continue
            k=int(np.argmin(abs(clock-t)))
            h=math.atan2(s[k,17],s[k,16])
            im=cv2.imdecode(images[f'v{i}'],1)
            for d in (0,-1,1,-2,2,-3):
                result=pose(scene,im,s[k+d,13:16],h)
                if result is not None:break
            if not result:continue
            q,score=result
            mask=np.flatnonzero(abs(clock-t)<.23)
            j=mask[np.argmin(np.linalg.norm(s[mask,13:16]-q,axis=1))]
            if xy(q,s[j,13:16])>.078 or abs(clock[j]-t)>.19:continue
            raw=row['zero']-zero
            got.append(dict(i=i,observed=scale(clock[j]),x=scale(q[0]),y=scale(q[1]),ratio=score,
                host=scale(t),frame=int(j),engine=scale(s[j,1]*.001),media=row['media'],
                present=scale(raw+row['shown']*.001),callback=scale(raw+row['callback']*.001),
                capture=scale(raw+row['capture']*.001)if row['capture']is not None else None))
    result={}
    for channel in ('host','callback','present','capture','media'):
        if not got or got[0][channel]is None:continue
        row=np.asarray([[q['i'],q['observed'],q[channel],q['engine'],q['x'],q['y']]for q in got])
        pairs=np.diff(row,axis=0)
        pairs=pairs[pairs[:,0]==1]
        if len(pairs)<3:continue
        stat={}
        for i,c in ((1,'wall'),(3,'engine')):
            delta=row[:,2]-row[:,i]
            err=pairs[:,2]-pairs[:,i]
            stat[c]=dict(absMedian=scale(np.median(abs(err))),absP95=scale(np.percentile(abs(err),95)),
                shift=scale(np.median(delta)),dispersion=scale(np.std(delta)))
        result[channel]=stat
        print(channel, len(row), len(pairs), stat,flush=True)
    save('sa-interval-'+name,dict(images=digest(NATIVE/f'{name}-sample.npz'),profile=digest(SOURCE/'sa_capture_clock.py'),
        rows=got,comparison=result,limit='Post-run timing calibration on a straight ride using measured trajectory seeds. Not a localization trial.'))


if __name__=='__main__':main(sys.argv[1])
