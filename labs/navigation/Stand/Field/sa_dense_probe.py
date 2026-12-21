"""Diagnostic recall only on material already scored before the metre index existed."""
from Field.sa_dense import *
from Field.sa_seeds import cache
from Field.sa_wide import raw_sweep,packet,NATIVE

def record_runs(bank,keys,version,channels):
    for name in keys:
        if not name.startswith(('district-','hold-','offset-')):raise ValueError('Development packet required')
        dest=cache(version,name)
        if dest.exists():raise FileExistsError(dest)
        sw,_=raw_sweep(*packet(name),1)
        feature=features(record(sw))
        trial={};elapsed=[]
        for mode,zone in channels:
            t=time.perf_counter()
            score,rotation=bank.evaluate(feature[mode],mode,zone)
            trial[mode+str(zone)]=selected(bank.eyes,score,rotation,3600)
            elapsed.append(scale(time.perf_counter()-t))
        np.savez(dest,**trial,elapsed=elapsed,source=digest(NATIVE/f'{name}-ring.npz'))
        q=next(p for p in read(NATIVE/f'{name}-truth.json')['skeleton']if p[0]>=0)
        eye=np.array(q[13:16])
        yaw=math.atan2(q[17],q[16])
        report=[]
        for key,rows in trial.items():
            d=np.linalg.norm(rows[:,:3]-eye,axis=1)
            h=abs((rows[:,3]-yaw+math.pi)%math.tau-math.pi)
            ok=np.flatnonzero((d<3.6)&(h<.115))
            if len(ok):
                j=int(ok[0]);report.append((key,j,round(float(d[j]),2),round(math.degrees(h[j]),1)))
        print(name,elapsed,report,flush=True)

if __name__=='__main__':
    modes=[(item[:-1],int(item[-1]))for item in sys.argv[2].split(',')]
    record_runs(Metre(),sys.argv[3:],sys.argv[1],modes)
