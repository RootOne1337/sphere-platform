"""Observed steering pulses only. No simulated trajectory or counterfactual pose."""
from Field.sa_response import NATIVE,np,read
from Field import RESULTS,digest,scale,stats,write
def rates(name):
 d=read(NATIVE/f'delivery-{name}.json')
 r=[v for v in d['rows']if 'decided'in v]
 if not r:return []
 t=np.array([v['t']for v in r]);yaw=np.unwrap([v['yaw']for v in r])
 events=[(x,k,m)for x,k,m in d['keys']if k in('a','d')and t[0]<x<t[-1]]
 result=[]
 for i,(start,k,on) in enumerate(events[:-1]):
    if on!=1 or events[i+1][1]!=k:continue
    end=events[i+1][0]
    v=r[max(np.searchsorted(t,start)-1,0)]
    if abs(v['peak'])>.035 or v['speed']<5.4:continue
    when=np.arange(-3,6)*.08
    y=np.interp(start+when,t,yaw)
    sign=1 if k=='a'else-1
    gap=start-events[i-1][0]if i else 5.
    nextgap=events[i+2][0]-end if i+2<len(events)else 5.
    if nextgap<.16:continue
    angle=np.rad2deg((y-y[3])*sign)
    m=np.searchsorted(t,start)-1
    if m<0 or abs(r[m]['lateral'])>.55:continue
    result.append([gap,end-start,nextgap,v['lateral'],v['turn']*sign,v['steerPredict']*sign,*angle])
 return result

def calculate(ids):
    samples=np.array([q for k in ids for q in rates(k)])
    out=[]
    for group,good in [('quiet',samples[:,0]>.4),('recent',samples[:,0]<.24)]:
        for lo,hi in [(0,.06),(.06,.095),(.095,.135),(.135,.185),(.185,.24),(.24,.35)]:
            p=samples[good&(samples[:,1]>lo)&(samples[:,1]<=hi)]
            if not len(p):continue
            out.append(dict(set=group,minimum=lo,maximum=hi,total=len(p),
                        dt=stats(p[:,1]),target=stats(np.rad2deg(p[:,5])),
                        change160=stats(p[:,8+3]),change240=stats(p[:,9+3]),change320=stats(p[:,10+3])))
    return dict(observed=len(samples),groups=out,sources={k:digest(NATIVE/f'delivery-{k}.json')for k in ids})


if __name__=='__main__':
    report=calculate(['ad','af','aj','al'])
    report.update(limits='Yaw from camera estimates, relative to key press. Positive follows the press. Straight segments over 5.4 m/s, lateral error up to 55 cm. Next input at least 160 ms after release. Later samples may include subsequent corrections. Non-causal observation.')
    for row in report['groups']:
        if row['minimum']==.06:print(row['set'],row['total'],row['change320']['p50'])
    write(RESULTS/'summary-sa-key-pulses.json',report)
