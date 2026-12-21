"""One compact contrast reference per original walking/road station. No captured camera input."""
from Field import *
from Field.context import directions
from Field.sa_resident import WorldRays,closing,resident,check_memory
from concurrent.futures import ThreadPoolExecutor
import hashlib

WIDTH=192
HEIGHT=16
STEP=WIDTH*HEIGHT//2+2*HEIGHT
BLOCK=6144
ALT=np.r_[np.linspace(.232,-.24,21,dtype='f'),np.linspace(-.27,-.88,11)].astype('f')[::2]
POINTS=WORLD/'positions.npz'
STORE=CACHE/'metre-log.q4'
STAMP=CACHE/'metre-log.json'

def origin():
    if len(ALT)!=HEIGHT:raise ValueError('Bad band spec')
    data=read(WORLD/'stations.json')
    if data['mapRevision']!=REV:raise ValueError('Different source')
    with np.load(POINTS,allow_pickle=False) as d:
        # positions.npz appends a different, coarser exterior set after the registered stations.
        eyes=np.ascontiguousarray(d['eyes'][:data['count']],'f')
    if eyes.shape!=(data['count'],3)or not np.isfinite(eyes).all():raise ValueError('Unverified station data')
    sources=['sa_instance.py','sa_resident.py','sa_metre.py']
    key=dict(revision=REV,cameras=digest(POINTS),count=len(eyes),alt=ALT.tolist(),width=WIDTH,step=STEP,
             generation={s:digest(SOURCE/s)for s in sources})
    return eyes,key

def encode(rgb,z):
    y=np.rint(rgb@np.array([.30,.55,.15],'f'))
    depth=z.reshape(-1,HEIGHT,WIDTH)
    log=np.log(np.where(depth>0,y.reshape(depth.shape),84.)+12.)
    center=np.rint((log.mean(2,keepdims=True)-2.4)*78.).clip(0,255)
    sigma=np.std(log,axis=2,keepdims=True)
    amplitude=np.rint((sigma+.28*sigma.mean(1,keepdims=True)+.012)*128.).clip(1,255)
    b=np.clip(np.rint((log-(center/78.+2.4))*384./amplitude),-7,7)+7
    b=np.where(depth>0,b,15).astype('u1')
    code=(b[:,::2,:]|(b[:,1::2,:]<<4)).transpose(0,2,1).reshape(len(b),-1)
    hdr=np.hstack([center[:,:,0],amplitude[:,:,0]]).astype('u1')
    return np.ascontiguousarray(np.hstack([code,hdr]))

def decode(data,sky=84.):
    raw=data[:,:-32].reshape(-1,WIDTH,8)
    q=np.stack((raw&15,raw>>4),3).reshape(len(raw),WIDTH,HEIGHT).transpose(0,2,1)
    center=data[:,-32:-16,None].astype('f')/78.+2.4
    amp=data[:,-16:,None].astype('f')/384.
    return np.where(q==15,np.float32(math.log(sky+12)),(q.astype('f')-7.)*amp+center)

def scan(world,eyes,table,executor):
    pending=None
    for i in range(0,len(eyes),144):
        part=eyes[i:i+144]
        rays=np.broadcast_to(table,(len(part),len(table),3))
        camera=np.broadcast_to(part[:,None,:],rays.shape)
        rgb,z=world.sample(camera.reshape(-1,3),rays.reshape(-1,3))
        if pending:yield pending.result()
        pending=executor.submit(encode,rgb,z)
    if pending:yield pending.result()

def check_block(raw,record):
    if len(raw)!=record['count']*STEP or hashlib.sha256(raw).hexdigest()!=record['sha256']:
        raise ValueError('Changed descriptor block')

def build():
    if any(p.is_symlink()or p.resolve()!=p.absolute()for p in (STORE,STAMP)):
        raise ValueError('Invalid cache target')
    eyes,meta=origin()
    if len(eyes)*STEP>6*2**30:raise ValueError('Atlas budget exceeded')
    if not STAMP.exists():
        if STORE.exists():raise FileExistsError(STORE)
        write(STAMP,dict(origin=meta,blocks=[],complete=False))
    state=read(STAMP)
    if state['origin']!=meta:raise ValueError('Rebuild requires a new index name')
    if not STORE.exists()and state['blocks']:raise FileNotFoundError(STORE)
    with STORE.open('r+b'if STORE.exists()else 'xb+')as file:
        total=0
        for record in state['blocks']:
            check_block(file.read(record['count']*STEP),record)
            total+=record['count']
        if file.tell()!=STORE.stat().st_size:raise ValueError('An uncommitted block needs review')
        if state['complete']:
            if total!=len(eyes):raise ValueError('Descriptor count mismatch')
            print('verified',total);return
        if shutil.disk_usage(HOME).free<20*2**30+STEP*(len(eyes)-total):raise OSError('Insufficient disk reserve')
        tic=time.perf_counter();base=total
        table=directions(np.arange(WIDTH)*math.tau/WIDTH,ALT).reshape(-1,3)
        with closing(WorldRays(threads=5))as world,ThreadPoolExecutor(max_workers=1)as executor:
            while total<len(eyes):
                if shutil.disk_usage(HOME).free<19*2**30:raise OSError('Disk reserve')
                check_memory(world.before,6.5)
                group=eyes[total:total+BLOCK]
                t=time.perf_counter()
                raw=np.concatenate(list(scan(world,group,table,executor))).tobytes()
                if len(raw)!=len(group)*STEP:raise ValueError('Short descriptors')
                file.write(raw);file.flush();os.fsync(file.fileno())
                total+=len(group)
                state['blocks'].append(dict(count=len(group),sha256=hashlib.sha256(raw).hexdigest(),seconds=scale(time.perf_counter()-t)))
                write(STAMP,state)
                if len(state['blocks'])%8==1 or total==len(eyes):
                    print('built',total,len(eyes),scale((time.perf_counter()-tic)/(total-base)*1000),resident(),flush=True)
        if file.tell()!=len(eyes)*STEP:raise ValueError('Incomplete reference')
        state.update(complete=True,bytes=file.tell(),sha256=digest(STORE))
        write(STAMP,state)
        print('complete',total,file.tell(),scale(time.perf_counter()-tic),flush=True)

if __name__=='__main__':build()
