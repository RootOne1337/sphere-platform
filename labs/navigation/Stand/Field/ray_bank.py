"""Rebuild a 192x16 polar index with a higher sampling rate near the horizon.
No training runs, target locations or camera rigs are used to choose map stations.
"""
from Field.survey_grid import *
from map_view import sc
import hashlib
import gc
sys.path.append(str(WORLD))
import scan_world as engine

STRIDE=LOBES*len(BANDS)//2
sc.MAP=NET
def design():
    if any(p.resolve()!=p.absolute()for p in (GRID,PACK,META)):raise RuntimeError('Invalid cache target')
    data=np.load(GRID)
    if str(data['spec'])!=SPEC or str(data['rev'])!=REV:raise ValueError('Stale plan')
    stamp=dict(spec=SPEC,rev=REV,grid=digest(GRID),az=LOBES,bands=BANDS.tolist(),range=sc.RANGE,
               levels=14,source=digest(Path(engine.__file__)),shader=digest(Path(sc.__file__)))
    return data,stamp

def raygrid():
    a,b=np.meshgrid(np.arange(LOBES)*math.tau/LOBES,BANDS,indexing='ij')
    vec=np.stack((np.cos(a)*np.cos(b),np.sin(a)*np.cos(b),np.sin(b)),axis=-1)
    return vec.reshape(-1,3).astype('f')

def pack(rgb,depth):
    y=np.einsum('ijk,k->ij',rgb,np.array([.30,.55,.15],'f'))
    y+=(189.-y)*np.minimum(.7,depth*np.float32(.000030))
    q=np.clip(np.rint(y*(1./14.)),0,14).astype('u1')
    q[depth==0]=15
    return q[:,::2]|(q[:,1::2]<<4)

def verify(f,state,start):
    for i,rec in enumerate(state['blocks']):
        size=(start[i+1]-start[i])*STRIDE
        block=f.read(size)
        if len(block)!=size or hashlib.sha256(block).hexdigest()!=rec['sha256']:
            raise IOError(f'Corrupt tile {i}')
    return f.tell()

def build():
    data,stamp=design()
    start,eyes,bounds=[data[k]for k in ('start','eyes','bounds')]
    if len(eyes)*STRIDE>1450*2**20:raise RuntimeError('Budget exceeded')
    if not META.exists():
        if PACK.exists():raise FileExistsError('Refusing to overwrite an unknown index')
        write(META,dict(stamp=stamp,blocks=[],complete=False))
    state=read(META)
    if state['stamp']!=stamp:raise ValueError('Stale index')
    begin=time.perf_counter();vectors=raygrid()
    with PACK.open('r+b'if PACK.exists()else 'x+b')as f:
        offset=verify(f,state,start)
        if state['complete']:
            if offset!=len(eyes)*STRIDE or f.read(1):raise ValueError('Unexpected recorded size')
            print('verified',offset)
            return
        if not offset and PACK.stat().st_size>int(np.max(np.diff(start)))*STRIDE:raise IOError('Invalid first tile')
        if PACK.stat().st_size>offset+int(np.max(np.diff(start)))*STRIDE:raise IOError('Unverified tail')
        f.truncate(offset)
        first=len(state['blocks'])
        for i in range(first,len(bounds)):
            if shutil.disk_usage(HOME).free<15*2**30:raise RuntimeError('Low disk space')
            x,y=map(int,bounds[i]);l,r=map(int,start[i:i+2])
            t=time.perf_counter()
            scene=engine.Scene((x,x+TILE,y,y+TILE),REV,texture_limit=256)
            sha=hashlib.sha256();missing=0
            for j in range(l,r,64):
                rgb,d=engine.sample_pixels(scene,eyes[j:min(j+64,r)],vectors)
                missing+=int((d==0).all(1).sum())
                buf=pack(rgb,d)
                f.write(buf);sha.update(buf)
            del scene
            if i%12==0:gc.collect()
            f.flush();os.fsync(f.fileno())
            if f.tell()!=r*STRIDE:raise IOError('Size mismatch')
            state['blocks'].append(dict(sha256=sha.hexdigest(),seconds=scale(time.perf_counter()-t),empty=missing))
            write(META,state)
            if (i-first)<3 or (i+1)%5==0:
                print(i+1,len(bounds),r,len(eyes),'sec',round(time.perf_counter()-begin,1),flush=True)
    state.update(complete=True,bytes=PACK.stat().st_size,sha256=digest(PACK))
    write(META,state)
    proof=dict(stamp=stamp,count=len(eyes),bytes=state['bytes'],sha256=state['sha256'],
               empty=sum(k['empty']for k in state['blocks']),seconds=scale(sum(k['seconds']for k in state['blocks'])),
               tiles=len(state['blocks']))
    save('ray-bank',proof)
    print(proof)
if __name__=='__main__':build()
