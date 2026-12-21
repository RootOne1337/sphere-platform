"""High recall candidate trial. Keep the wide pool separate from navigation."""
from Field.multilight import *
from scipy.ndimage import gaussian_filter1d
from Field.survey_grid import LOBES,BANDS

def best(catalog,q,n,output,name):
    score=catalog.evaluate(q)*catalog.factor
    ids=np.argpartition(score,-n)[-n:]
    sel=ids[np.argsort(-score[ids])]
    units=144 if hasattr(catalog,'ids')else LOBES
    where=catalog.ids[sel]if units==144 else sel
    output[name]=np.column_stack([catalog.eyes[sel],catalog.heading[sel].astype(float)*math.tau/units,
                                  score[sel],where]).astype('f')

def expand(bank,sweep,n=1536):
    out={}
    for channel,desc in variants(sweep):
        if channel in ('lum','sky'):best(bank.wide,desc,n,out,'q'+channel)
    for channel,desc in horizon.signatures(sweep):
        best(bank.detail,desc,n,out,'h'+channel)
    for channel,desc in channels(sweep):
        if channel in ('low','edges','tint'):best(bank.detail,desc,n,out,'h'+channel)
        if channel in ('lum','low','edges'):best(bank.neutral,desc,n,out,'n'+channel)
    return out

def study(bank,tag,only_missing=True):
    old=read(RUNS/f'g5-{tag}.json')
    keep=set(r['id']for r in old if not r['record']['accepted']or not only_missing)
    out={}
    for name,batch in data(tag):
        f=CACHE/f'wide-{tag}-{name}.npz'
        if name not in keep or f.exists():continue
        origin=time.perf_counter()
        try:sweep=calibrate(batch,tag)
        except ValueError:continue
        before=time.perf_counter()
        heads=expand(bank,sweep)
        now=time.perf_counter()
        np.savez_compressed(f,**heads)
        out[name]=(scale(before-origin),scale(now-before))
        print(tag,name,*(out[name]),flush=True)
    write(CACHE/f'wide-{tag}-time.json',out)

def diagnose(tag,metres=5.,yaw=.085):
    truth=labels(tag);r=[]
    for f in sorted(CACHE.glob(f'wide-{tag}-*.npz')):
        key=f.stem[len(tag)+6:]
        a=truth[key]
        tab=np.load(f)
        line={}
        for chan,x in tab.items():
            d=np.linalg.norm(x[:,:3]-a['pos'],axis=1)
            g=abs((x[:,3]-a['yaw']+math.pi)%math.tau-math.pi)
            val=(d<=metres)&(g<=yaw)
            ranks=np.flatnonzero(val)
            line[chan]=int(ranks[0]+1)if len(ranks)else None
        print(key,' '.join(str(v or '-')for v in line.values()))
        r.append(dict(id=key,line=line))
    if r:print('columns',list(r[0]['line']))
    write(CACHE/f'wide-{tag}-recall.json',r)
if __name__=='__main__':
    args=sys.argv[1:]or ['unseen','survey','classic','blind-v2','holdout-v3','retained']
    bank=LightingMap()
    for tag in args:study(bank,tag);diagnose(tag)
