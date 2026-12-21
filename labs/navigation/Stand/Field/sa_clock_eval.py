"""One-frame prediction comparison on identical real control windows. Observer stays in scoring."""
from Field import *
from Field.sa_clock_drive import integrate
from Field.sa_session import NATIVE


def observations(name):
    trace=NATIVE/(name+'.json')
    d=read(trace)
    events=d['keys']
    anchors=d['rows']
    log=np.asarray(d['skeleton'])
    inside=(log[:,11]>0)&(log[:,0]>=anchors[0]['t']-.5)&(log[:,0]<=anchors[-1]['t']+.5)
    log=log[inside]
    clock=log[:,0]
    distance=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(log[:,2:4],axis=0),axis=1))]
    times=np.array([v['t']for v in anchors])
    actual=np.interp(times,clock,distance)
    # A centred 240 ms reference suppresses simulator tick quantisation.
    observed=(np.interp(times+.12,clock,distance)-np.interp(times-.12,clock,distance))/.24
    j=0
    history=[]
    held=set()
    rows=[]
    for i,(before,after)in enumerate(zip(anchors,anchors[1:])):
        start=before['t']
        end=after['t']
        dt=end-start
        while j<len(events)and events[j][0]<=end:
            _,key,on=events[j]
            if on:held.add(key)
            else:held.discard(key)
            history.append(events[j])
            j+=1
        if not (before['accepted']and .018<dt<.20 and start>clock[0]+.15 and end<clock[-1]-.15):continue
        slope=before.get('slope',0.)
        recent=[k for t,k,on in history[-12:]if start<t<=end]
        if 's'in recent:kind='brake'
        elif 'w'in recent:kind='throttle'
        else:kind='held'
        results=[]
        for seq in ([],history):
            v,dist=integrate(before['speed'],dt,held,slope,seq,end)
            results.extend((abs(v-observed[i+1]),abs(dist-actual[i+1]+actual[i])))
        rows.append((kind,results))
    def summarize(values):
        mat=np.array(values)
        if not len(mat):return dict(n=0)
        return dict(n=len(mat),average=list(map(scale,mat.mean(0))),p95=list(map(scale,np.quantile(mat,.95,axis=0))))
    return dict(name=name,trace=digest(trace),groups={k:summarize([v for mode,v in rows if mode==k or k=='all'])for k in ('brake','throttle','held','all')})


if __name__=='__main__':
    import psutil
    p=psutil.Process()
    p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    p.cpu_affinity(p.cpu_affinity()[-3:])
    cases=[]
    for code in ('midnight','steppe','northday','am','aj','af'):
        out=observations('delivery-'+code)
        cases.append(out)
        print(code,out['groups']['brake'],out['groups']['all'],flush=True)
    save('sa-drive-clock',dict(rows=cases,model=digest(SOURCE/'sa_clock_drive.py'),
         columns=['speed error m/s using keys at frame end','travel error m using keys at frame end',
                  'speed error m/s with key timing','travel error m with key timing'],
         limits='Identical previous visual estimate. Inputs logged through the camera timestamp. Does not measure closed-loop motion.'))
