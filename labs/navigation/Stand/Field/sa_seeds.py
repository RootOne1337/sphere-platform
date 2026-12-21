"""Rotation- and lighting-tolerant search. Retain the intermediate proposals for stage diagnostics."""
from Field.sa_hybrid import *
from Field.sa_store import Live
from Field.sa_gradient import Vertical
from Field.stereo import cull,pools
from Field.sa_wide import raw_sweep
from Field.sa_session import NATIVE
from Field.sa_sweep import packet
import re

def selected(eyes,score,direction,n=160):
    indices=np.argpartition(score,-n)[-n:]
    sel=indices[np.argsort(-score[indices])]
    return np.column_stack([eyes[sel],direction[sel].astype(float)*math.tau/192.,score[sel],sel]).astype('f')

def unique(values,n):
    if len(values)<=n:return values
    position=np.rint(values[:,:3]*4).astype('i8')
    codes=(position[:,0]*100000+position[:,1])*10000+position[:,2]
    keys=codes*192+(np.rint(values[:,3]*(192./math.tau)).astype('i8')%192)
    return values[np.sort(np.unique(keys,return_index=True)[1])[:n]]

class Enhanced(Live):
    def __init__(self):
        started=time.perf_counter()
        super().__init__()
        self.vertical=Vertical()
        self.init=scale(time.perf_counter()-started)
        self.deviceBytes+=self.vertical.bytes

def collect(bank,sw,k=140,*,stop=None,peaks=None):
    tick=time.perf_counter()
    first,record,extra=global_pool(bank,sw)
    if stop is not None and stop.is_set():return None
    for name,catalog in [('htint',bank.detail),('nedges',bank.neutral)]:
        raw=catalog.evaluate(extra[name[1:]])*catalog.factor
        record[name]=selected(catalog.eyes,raw,catalog.heading,k)
    roof=bank.roof.evaluate(sw,k)
    base=pools(record,roof,k);record.update(roof)
    ready=time.perf_counter()
    if stop is not None and stop.is_set():return None
    raw,dirs=bank.vertical.search(sw)
    record['slope']=selected(bank.vertical.eyes,raw,dirs,1100)
    record['scaled']=selected(bank.vertical.eyes,raw*bank.vertical.factor,dirs,300)
    # Reserve room for rare appearance hypotheses.
    pts=unique(np.vstack([base,record['slope'][:640],record['scaled']]),2150)
    indexed=time.perf_counter()
    if stop is not None and stop.is_set():return None
    if peaks is not None:peaks(dict(record))
    result,delay,samples=bank.map.locate(pts,sw,return_samples=True)
    if stop is not None and stop.is_set():return None
    candidates=cull(result,bank.per_channel)
    stages,times=bank.warp.solve(candidates,sw,extra=True,samples=samples,beam=bank.beam)
    bundle={**record,**result,'coarse':pts,'seeds':candidates,**{f'iter{i}':r for i,r in enumerate(stages)}}
    details=dict(base=scale(ready-tick),extra=scale(indexed-ready),delay=delay,refine=times,elapsed=scale(time.perf_counter()-tick))
    return first,stages[-1],details,bundle

def hits(rows,limit=60):
    out=[]
    for row in rows:
        h=Hit(int(row[5]),row[:3].tolist(),angle(float(row[3])),float(row[4]))
        if any(math.dist(h.eye,p.eye)<1.9 and abs(angle(h.heading-p.heading))<.055 for p in out):continue
        out.append(h)
        if len(out)==limit:break
    return out

def cache(run,key):
    if not all(re.fullmatch('[a-z0-9-]+',v)for v in [run,key]):raise ValueError('Unsafe name')
    return CACHE/f'seeds-{run}-{key}.npz'

def diagnose(bank,name,run):
    dest=cache(run,name)
    origin=NATIVE/f'{name}-ring.npz'
    if not dest.exists():
        try:sw,_=raw_sweep(*packet(name),1)
        except ValueError as exc:
            print(name,str(exc),flush=True);return
        first,rows,details,raw=collect(bank,sw)
        anchors=np.array([list(h.eye)+[h.heading,h.score,0]for h in first],dtype='f')
        np.savez(dest,**raw,candidates=anchors,seconds=details['elapsed'],source=digest(origin),
            version=digest(Path(__file__)))
    with np.load(dest,allow_pickle=False)as data:
        if str(data['source'])!=digest(origin):raise ValueError('Different photo')
        truth=read(NATIVE/f'{name}-truth.json')
        q=next(s for s in truth['skeleton']if s[0]>=0)
        def where(key):
            row=data[key]
            if not len(row):return '-'
            d=np.linalg.norm(row[:,:3]-q[13:16],axis=1)
            err=abs((row[:,3]-q[9]+math.pi)%math.tau-math.pi)
            valid=np.flatnonzero((d<7.)&(err<.16))
            return str(valid[0])if len(valid)else '-'
        groups=['slope','coarse','combined','contrast','color','global','seeds']+[k for k in data if k.startswith('iter')]
        print(name,float(data['seconds']),' '.join(map(where,groups)),flush=True)

if __name__=='__main__':
    bank=Enhanced()
    for name in sys.argv[2:]or [f'district-{k:02d}'for k in range(24)]+[f'offset-{k:02d}'for k in range(14)]:
        diagnose(bank,name,sys.argv[1])
