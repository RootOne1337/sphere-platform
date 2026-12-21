"""Validation on separately recorded throttle intervals. None of the audit data enters the rider."""
from Field.sa_bike import *
from Field.sa_strip_ncc import coast,feasible
import psutil

def audit(name):
    trace=NATIVE/f'delivery-{name}.json'
    d=read(trace)
    allx=[]
    v=np.asarray([u for u in d['skeleton']if u[11]==1 and u[12]==1 and u[0]>=0.])
    p=v[:,13:16];t=v[:,0]
    delta=np.linalg.norm(np.diff(v[:,2:4],axis=0),axis=1)
    dist=np.r_[0,np.cumsum(delta)]
    def local(i,j):return (dist[j]-dist[i])/max(.001,.001*(v[j,1]-v[i,1]))
    keys=d['keys'];m=0;held=set()
    for i in range(8,len(t)-10):
        while m<len(keys)and keys[m][0]<t[i-8]:
            _,k,on=keys[m];m+=1
            if on:held.add(k)
            else:held.discard(k)
        if m<len(keys)and keys[m][0]<t[i+8]or any(k in held for k in ('s','Space')):continue
        a,b=local(i-6,i-1),local(i+1,i+6)
        if min(a,b)<2.8 or max(a,b)>11:continue
        elapsed=(v[i+4,1]-v[i-3,1])*.001
        tilt=(p[i+6,2]-p[i-6,2])/(dist[i+6]-dist[i-6])
        nominal=predicted(a,elapsed,held)
        old=coast(nominal,elapsed,held,tilt)
        new=coast(nominal,elapsed,held,tilt,a)
        allx.append([tilt,int('w'in held),a,(b-a)/elapsed,(b-old)/elapsed,(b-new)/elapsed])
    data=np.asarray(allx).reshape(-1,6)
    up=data[(data[:,0]>.10)&(data[:,1]==1)&(data[:,2]>4.7)]
    if not np.allclose(data[data[:,0]<.06,4],data[data[:,0]<.06,5]):raise AssertionError('Changed flat or descending calibration')
    out=dict(tag=name,digest=digest(trace),windows=len(data),climbs=len(up))
    if len(up):
        out.update(measured=stats(up[:,3]),baseline=stats(abs(up[:,4])),revised=stats(abs(up[:,5])))
    stamps=np.asarray(d['skeleton'])
    flagged=[]
    for i,x in enumerate(d['rows']):
        band=x.get('strip')
        if not band or feasible(band['shift'],band['correlation']):continue
        obs=stamps[np.argmin(abs(stamps[:,0]-x['t']))]
        flagged.append(dict(t=x['t'],s=x['s'],offset=band['shift'][1],support=band['correlation'],
                            nearest=scale(xy(obs[13:16],x['eye']))))
    out.update(road=sum('strip'in r for r in d['rows']),flagged=flagged)
    return out

if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    cases=[audit(n)for n in sys.argv[2:]]
    for x in cases:print(x['tag'],x['climbs'],x.get('baseline',{}).get('p50'),x.get('revised',{}).get('p50'),x['road'],len(x['flagged']))
    save('sa-climb-audit-'+sys.argv[1],dict(cases=cases,units='m/s² for accelerations, m for road displacement',
        scope='Overlapping samples from previous trials. The observer is only used in this audit. Flagged corrections require another visual test.'))
