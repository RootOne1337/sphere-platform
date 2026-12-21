"""Count sensing latency with and without the cost of generating an image in a simulator."""
from Field.visride import *
def split(tag):
    job=read(RUNS/(tag+'.json'))
    data=np.load(RUNS/(tag+'-observations.npz'));c=data['stages'];ev=data['events']
    if not np.all(abs(c[:,0]-ev[:,0])<1.e-6):raise ValueError('Different timestamps')
    totals=c[:,1:].sum(1)
    exceed=np.flatnonzero(totals>1/job['rate'])
    stages=list(job['stageTiming'])
    rows=[dict(i=int(i),clock=scale(c[i,0]),dominant=stages[int(c[i,1:].argmax())],
           seconds=scale(totals[i]),parts=[scale(x)for x in c[i,1:]])for i in exceed]
    out=dict(id=tag,physics=30,hz=job['rate'],wait=job.get('cacheWait'),frames=len(c),arrived=job['result']=='arrived',
        counts=dict(Counter(r['dominant']for r in rows)),latency=job['stageTiming'],full=stats(totals),
        processingAfterRead=stats(c[:,1]+c[:,3]),sensing=job['sensing'],overFull=len(rows),late=rows,
        slowest=dict(t=scale(c[totals.argmax(),0]),parts=c[totals.argmax(),1:].tolist()),cold=job['detector']['total'])
    print('stages',out['counts'],out['latency'],out['slowest'],flush=True)
    save('stages-'+tag,out)
    return out

if __name__=='__main__':
    tag='timing-dock-0-day'
    drive('dock-0','day',tag,seed=612)
    split(tag)
