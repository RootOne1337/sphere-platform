"""RGB-D support where the original walking and road strips have no nearby station.
Build a separate, bounded, seekable file keyed by the frozen map geometry.
"""
from Field import *
from Field.survey_grid import GRID,TILE
import hashlib

STORE=CACHE/'exterior-24.rgbd'
STATE=CACHE/'exterior-24.json'
WIDTH=72
COUNT=WIDTH*8
SIZE=3*COUNT
VERSION='rgbd-24b-r1'
# A channel for inverse projection only. Optimize the final pose using the original geometry.
RANGES=np.r_[0,np.rint(np.geomspace(80.,16000.,255))].astype('<u2')
CODES=np.rint(np.clip(np.log(np.maximum(1.,np.arange(65536)/80.))/math.log(200.),0,1)*254+1).astype('u1')
CODES[0]=0

def geometry():
    p=np.load(GRID)
    if str(p['rev'])!=REV:raise ValueError('Newer ground map required')
    idx=p['kind']==0
    return p['eyes'][idx],p['bounds'],np.searchsorted(np.flatnonzero(idx),p['start'])
def encode(rgb,d):
    if rgb.shape!=(len(d),COUNT,3)or d.shape!=(len(d),COUNT):raise ValueError('Expected eight bands')
    v=rgb.astype('<u2')
    word=((v[:,:,0]>>3)<<11)|((v[:,:,1]>>2)<<5)|(v[:,:,2]>>3)
    return np.concatenate([word.view('u1'),CODES[d]],axis=1)
def decode(buffer):
    n=len(buffer)
    if buffer.shape!=(n,SIZE):raise ValueError('Corrupt extra depth')
    c=np.zeros((n,12,72),'<u2');d=np.zeros_like(c)
    c[:,2:10]=buffer[:,:2*COUNT].view('<u2').reshape(n,8,72)
    d[:,2:10]=RANGES[buffer[:,2*COUNT:]].reshape(n,8,72)
    return c,d

def check_files():
    for path in (STORE,STATE,GRID):
        if path.resolve()!=path.absolute()or not path.is_relative_to(CACHE):raise ValueError('Unexpected path')
def open_map():
    check_files()
    meta=read(STATE);eyes,_,_=geometry()
    if not(meta['complete']and meta['map']==REV and meta['spec']==VERSION and meta['grid']==digest(GRID)
           and STORE.stat().st_size==len(eyes)*SIZE and meta['sha256']==digest(STORE)):
        raise ValueError('Incomplete map cache')
    return eyes,np.memmap(STORE,mode='r',dtype='u1',shape=(len(eyes),SIZE))
def build():
    from Field.ray_bank import engine,sc
    import gc
    check_files()
    eyes,bounds,offset=geometry()
    if SIZE*len(eyes)>695*2**20:raise ValueError('Exterior cache budget')
    spec=dict(map=REV,spec=VERSION,grid=digest(GRID),stations=len(eyes),sample=digest(Path(engine.__file__)),
              renderer=digest(Path(sc.__file__)),depth=digest(Path(__file__)))
    if not STATE.exists():
        if STORE.exists():raise FileExistsError(STORE)
        write(STATE,dict(**spec,complete=False,tiles=[]))
    data=read(STATE)
    if any(v!=data[k]for k,v in spec.items()):raise ValueError('Cannot mix map revisions')
    rays=engine.rays().reshape(12,72,3)[2:10].reshape(COUNT,3)
    lat=np.arcsin(rays[:,2]).reshape(8,72)[:,0]
    if not np.allclose(lat,np.linspace(.78,-.9,12)[2:10],atol=1.e-6):raise ValueError('Unexpected angular samples')
    t=time.perf_counter()
    with STORE.open('r+b'if STORE.exists()else'x+b')as f:
        for i,k in enumerate(data['tiles']):
            n=(offset[i+1]-offset[i])*SIZE
            buf=f.read(n)
            if len(buf)!=n or hashlib.sha256(buf).hexdigest()!=k['sha']:raise IOError('Block digest mismatch')
        if data['complete']:
            if f.read(1)or data['sha256']!=digest(STORE):raise ValueError('Corrupt map')
            print('verified',f.tell());return
        if STORE.stat().st_size-f.tell()>SIZE*np.diff(offset).max():raise ValueError('Unexpected map trailer')
        f.truncate()
        first=len(data['tiles'])
        for i in range(first,len(bounds)):
            if shutil.disk_usage(HOME).free<15*2**30:raise RuntimeError('Free space guard')
            x,y=map(int,bounds[i]);l,r=map(int,offset[i:i+2])
            tick=time.perf_counter();h=hashlib.sha256();empty=0;worst=0.
            if r>l:
                scene=engine.Scene((x,x+TILE,y,y+TILE),REV,texture_limit=256)
                for j in range(l,r,160):
                    rgb,d=engine.sample_pixels(scene,eyes[j:min(j+160,r)],rays)
                    buf=encode(rgb,d)
                    if j==l:
                        c,depth=decode(buf)
                        assert np.array_equal(depth[:,2:10].reshape(-1,COUNT)>0,d>0)
                        a=d.astype(float);sel=(a>=80)&(a<=16000)
                        err=np.abs(depth[:,2:10].reshape(-1,COUNT)-a)/a.clip(1.)
                        worst=float(np.max(err[sel],initial=0))
                        if worst>.024:raise ValueError('Range quantization')
                    h.update(buf);f.write(buf)
                    empty+=int((d==0).all(1).sum())
                del scene
            if (i%24)==0:gc.collect()
            f.flush();os.fsync(f.fileno())
            if f.tell()!=SIZE*r:raise ValueError('Station count changed')
            data['tiles'].append(dict(sha=h.hexdigest(),seconds=scale(time.perf_counter()-tick),empty=empty,maxRelative=scale(worst)))
            write(STATE,data)
            if i-first<3 or (i+1)%10==0:print(i+1,len(bounds),r,len(eyes),scale(time.perf_counter()-t),flush=True)
    data.update(complete=True,bytes=STORE.stat().st_size,sha256=digest(STORE))
    write(STATE,data)
    open_map()
    summary={k:v for k,v in data.items() if k!='tiles'}
    summary.update(tiles=len(data['tiles']),empty=sum(a['empty']for a in data['tiles']),
            maxRelative=max(a['maxRelative']for a in data['tiles']),seconds=scale(sum(a['seconds']for a in data['tiles'])))
    save('exterior-depth',summary)
    print(summary,flush=True)
if __name__=='__main__':build()
