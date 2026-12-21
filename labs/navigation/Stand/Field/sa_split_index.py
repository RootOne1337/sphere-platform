"""Refresh only the metre stations that can see a repaired material group."""
from Field.sa_metre import *
from Field.sa_split_mesh import SplitRays,REPORT,PACK
from Field.surfaces import scene_db,source
from Field.sa_resident import psutil

DELTA=CACHE/'split-delta-v2.npz'
INFO=CACHE/'split-delta-v2.json'
def signature():
    return dict(base=read(STAMP)['sha256'],map=source(),repair=digest(REPORT),
                pack=dict(size=PACK.stat().st_size,mtime=PACK.stat().st_mtime_ns),
                material=digest(SOURCE/'sa_split_mesh.py'),generation=digest(SOURCE/'sa_split_index.py'))

def range_ids(eyes):
    # The source ray cast has a hard 160 metre limit including translucent skips.
    # Satellite positions outside this bound cannot observe a changed triangle.
    u,v=eyes[:,:2].T
    active=np.zeros(len(u),bool)
    with closing(scene_db())as db:
        for name in read(REPORT)['repaired']:
            stmt='select s.minx,s.maxx,s.miny,s.maxy from model m join instance i on i.model=m.id join spatial s on s.id=i.id where m.name=?'
            for a,b,c,e in db.execute(stmt,(name,)):
                active|=np.hypot(u-np.clip(u,a,b),v-np.clip(v,c,e))<=160.5
    return np.flatnonzero(active).astype('i4')

class Overlay:
    def __init__(self):
        info=read(INFO)
        if info['input']!=signature()or digest(DELTA)!=info['sha256']:raise ValueError('Stale material correction')
        with np.load(DELTA,allow_pickle=False)as data:
            self.ids=data['ids'];self.rows=data['rows']
        if not len(self.ids)or self.ids.dtype!=np.int32 or self.ids[0]<0 or self.ids[-1]>=info['stations']or not np.all(np.diff(self.ids)>0):raise ValueError('Unsorted station ids')
        if self.rows.dtype!=np.uint8 or self.rows.shape!=(len(self.ids),STEP)or len(self.ids)!=info['changed']:raise ValueError('Bad correction data')
        self.patched=0
    def apply(self,b,start,n):
        if len(b)!=n*STEP:raise ValueError('Truncated base data')
        a,j=np.searchsorted(self.ids,(start,start+n))
        if a==j:return b
        out=np.frombuffer(b,dtype='u1').reshape(n,STEP).copy()
        out[self.ids[a:j]-start]=self.rows[a:j]
        self.patched+=int(j-a)
        return out.tobytes()

def build():
    if INFO.exists():return check(read(INFO))
    if DELTA.exists():raise FileExistsError('Refusing to overwrite an existing delta')
    start=time.perf_counter()
    eyes,key=origin()
    state=read(STAMP)
    if state['origin']!=key or not state['complete']or STORE.stat().st_size!=state['bytes']:raise ValueError('Invalid base atlas')
    idx=range_ids(eyes)
    if not 0<len(idx)<260000:raise ValueError('Unexpected incidence')
    print('near',len(idx),'total',len(eyes),flush=True)
    tag=signature()
    before=resident()
    table=directions(np.arange(WIDTH)*math.tau/WIDTH,ALT).reshape(-1,3)
    changed=[];rows=[]
    with closing(SplitRays(threads=3))as scene,ThreadPoolExecutor(max_workers=1)as executor,STORE.open('rb')as raw:
        cursor=0;seen=0
        for item in state['blocks']:
            n=item['count'];block=raw.read(n*STEP);check_block(block,item)
            a,b=np.searchsorted(idx,(cursor,cursor+n))
            if b>a:
                check_memory(before,6.0)
                ids=idx[a:b]
                ref=np.frombuffer(block,'u1').reshape(n,STEP)[ids-cursor]
                out=np.concatenate(list(scan(scene,eyes[ids],table,executor)))
                mask=np.any(ref!=out,axis=1)
                changed.append(ids[mask]);rows.append(out[mask])
                seen+=len(ids)
                if len(rows)%20==1:print('checked',seen,sum(map(len,rows)),resident()-before,flush=True)
            cursor+=n
        if seen!=len(idx)or cursor!=len(eyes):raise ValueError('Incomplete coverage')
        repairs=scene.repairs
    v=np.concatenate(changed);q=np.vstack(rows)
    if signature()!=tag:raise ValueError('Inputs changed')
    partial=DELTA.with_suffix('.partial')
    with partial.open('xb')as handle:np.savez(handle,ids=v,rows=q)
    partial.replace(DELTA)
    info=dict(input=tag,sha256=digest(DELTA),bytes=DELTA.stat().st_size,stations=len(eyes),candidate=len(idx),
              changed=len(v),unchanged=len(eyes)-len(v),rays=len(idx)*WIDTH*HEIGHT,repairs=repairs,
              seconds=scale(time.perf_counter()-start))
    write(INFO,info)
    check(info)

def check(info):
    o=Overlay()
    state=read(STAMP)
    with STORE.open('rb')as raw:
        cursor=0
        for item in state['blocks']:
            n=item['count'];b=raw.read(n*STEP)
            check_block(b,item)
            data=np.frombuffer(o.apply(b,cursor,n),'u1').reshape(n,STEP)
            changed=np.flatnonzero(np.any(data!=np.frombuffer(b,'u1').reshape(n,STEP),axis=1))
            i,j=np.searchsorted(o.ids,(cursor,cursor+n))
            if not np.array_equal(o.ids[i:j],changed+cursor)or not np.array_equal(o.rows[i:j],data[changed]):raise AssertionError('Load mismatch')
            cursor+=n
    if o.patched!=len(o.ids)or cursor!=info['stations']:raise AssertionError(o.patched)
    save('sa-split-index',dict(**info,verified=o.patched))
    print('verified',o.patched,info['seconds'],info['bytes'],flush=True)
if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    build()
