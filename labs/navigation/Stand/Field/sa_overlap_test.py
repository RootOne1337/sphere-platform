"""Paired calibration checks on unchanged packets. Reject incomplete or stationary sweeps."""
from Field.sa_benchmark import FIRST,summarize,grade
from Field.sa_sweep import *

def compare():
    group=[]
    for name in FIRST:
        images,ts=packet(name)
        ids,h,rep=bearings(images,ts)
        seq=[images[j]for j in ids]
        st=time.perf_counter();a,_=stitch(seq,h)
        slow=scale(time.perf_counter()-st)
        st=time.perf_counter();b,_=project(seq,h)
        fast=scale(time.perf_counter()-st)
        v=np.abs(np.array(a,dtype='i2')-np.array(b,dtype='i2'))
        fraction=float((v>2).mean())
        if v.mean()>.01 or fraction>.0005:raise ValueError((name,fraction))
        r={}
        for ver in ['place-v2','place-v3','place-v4']:
            old=read(NATIVE/f'{name}-{ver}.json')
            after=grade(name,ver)
            r[ver]=dict(prepared=old['preparation']['prepared'],reported=after['accepted'],accuracy=after['accurate'],
                          xy=after.get('error'),heading=after.get('degrees'),time=after['combined'])
        if not r['place-v4']['accuracy']or r['place-v4']['time']>10.:raise ValueError((name,r))
        group.append(dict(id=name,links=rep['edges'],frames=len(ids),gap=rep['coverageGap'],before=slow,
                          after=fast,mean=round(float(v.mean()),8),changedAbove2=round(fraction,8),variants=r))
    blank=np.full_like(images[0],102)
    bad=[('blank',[blank]*len(images),ts),('frozen',[images[0]]*len(images),ts),
         ('first',[blank]+images[1:],ts),('time',images,np.zeros_like(ts)),
         ('partial',images[:12],ts[:12]),('shuffled',images[::2]+images[1::2],ts)]
    checks={}
    for label,seq,times in bad:
        try:prepare(seq,times)
        except ValueError as ex:checks[label]=str(ex)
        else:raise ValueError('Accepted malformed scan '+label)
    save('sa-overlap',dict(development=True,tests=group,rejected=checks,
         limits='Fixed raw inputs, repeated development. Projector compared at the same measured angles. V2 and V4 replays on the same host under different background loads.'))
    print('passed',len(group),'paired and',len(checks),'negative checks',flush=True)

if __name__=='__main__':compare()
