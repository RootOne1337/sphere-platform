"""Bounded pedestrian geometry for the full resident mesh. No camera data or itineraries."""
from Field import *
from Field.grid_memory import network,metrics,BUDGET
from Field.footprint import WIDTH,MAX_DIFF,key as original
from Field.walknet import walking_mesh,pavement
from Field.sa_split_mesh import SplitRays
from Field.sa_split_index import INFO
from scipy.sparse import diags
from contextlib import closing
from functools import lru_cache
import copy,hashlib,psutil,cv2

BASE=CACHE/'sidewalk-3d'
LIMIT=6*2**20

@lru_cache(maxsize=1)
def revision():
    return hashlib.sha256(json.dumps([REV,digest(INFO),WIDTH,MAX_DIFF,'contact-v1',
        *[digest(SOURCE/n)for n in ('sa_instance.py','sa_resident.py','sa_split_mesh.py')]]).encode()).hexdigest()

def target(graph):
    if BASE.resolve()!=BASE.absolute():raise RuntimeError('Invalid support directory')
    BASE.mkdir(exist_ok=True)
    tag=hashlib.sha256(graph.points.tobytes()+revision().encode()).hexdigest()
    p=BASE/(tag+'.npz')
    if p.resolve()!=p.absolute():raise ValueError('Unsafe support cache')
    return p

def contact(scene,points):
    offsets=np.array([[0,0,0],[WIDTH,0,0],[0,WIDTH,0],[-WIDTH,0,0],[0,-WIDTH,0]])
    output=np.zeros(len(points),'u1')
    for start in range(0,len(points),24000):
        part=points[start:start+24000]
        origin=(part[:,None,:]+offsets[None,:,:]+[0.,0.,.70]).reshape(-1,3)
        direction=np.zeros(origin.shape,'f');direction[:,2]=-1.
        _,depth=scene.sample(origin.astype('f'),direction)
        delta=depth.reshape(len(part),-1)-.70
        output[start:start+len(part)]=(abs(delta)<=MAX_DIFF).all(1)&(np.ptp(delta,axis=1)<.27)
    return output

def load_or_create(graph,scene):
    path=target(graph);warm=path.exists()
    if warm:
        with np.load(path,allow_pickle=False)as data:
            bits=np.unpackbits(data['support'])[:len(graph.points)]
            if (data['size']!=len(bits)or len(bits)!=len(graph.points)or str(data['source'])!=revision()or
                hashlib.sha256(bits).hexdigest()!=str(data['sha'])):raise ValueError('Different ground mask')
    else:
        bits=contact(scene,graph.points)
        packed=np.packbits(bits)
        if sum(v.stat().st_size for v in BASE.glob('*.npz'))+packed.nbytes+4096<LIMIT:
            tmp=path.with_suffix('.partial')
            with tmp.open('xb')as handle:
                np.savez_compressed(handle,support=packed,size=len(bits),source=revision(),sha=hashlib.sha256(bits).hexdigest())
            tmp.replace(path)
    return bits,dict(warm=warm,saved=path.exists(),count=len(bits),valid=int(bits.sum()),sha=hashlib.sha256(bits).hexdigest())

def prepared(graph,scene):
    tic=time.perf_counter()
    solid=copy.copy(graph)
    bits,summary=load_or_create(graph,scene)
    # The two geometry sources differ near a handful of boundaries.
    # An existing denial is never converted to a pass by a cache substitution.
    old=original(graph)
    if old.exists():
        with np.load(old,allow_pickle=False)as data:
            prior=np.unpackbits(data['support'])[:len(bits)]
            if (data['size']!=len(bits) or str(data['rev'])!=REV or
                hashlib.sha256(prior).hexdigest()!=str(data['hash'])):raise ValueError('Previous material check changed')
            summary['conflicts']=int(np.sum(bits!=prior))
            bits=bits&prior
    summary['admitted']=int(bits.sum())
    matrix=diags(bits.astype('f'))
    solid.weights=(matrix@graph.weights@matrix).tocsr()
    solid.weights.eliminate_zeros()
    return graph,solid,summary,scale(time.perf_counter()-tic)

def survey(label,low,high):
    if not label.isalpha()or not 0<=low<high<=42:raise ValueError('Batch')
    dest=RESULTS/f'summary-sa-walk-static-{label}.json'
    if dest.exists():raise FileExistsError(label)
    tic=time.perf_counter()
    state=dict(revision=revision(),before=metrics(),rows=[],complete=False,limits='Static districts in the existing pavement catalog. No visual recognition or movement. Startup and query clocks are separate.')
    with closing(SplitRays(threads=2))as scene,walking_mesh()as nav,pavement(nav)as surface:
        for district in read(CACHE/'blocks.json')[low:high]:
            i=district['id']
            t=time.perf_counter()
            try:
                graph,hit=network(nav,surface,district['center'])
                delay=scale(time.perf_counter()-t)
                bits,summary=load_or_create(graph,scene)
                old=original(graph)
                if old.exists():
                    with np.load(old,allow_pickle=False)as f:
                        prior=np.unpackbits(f['support'])[:len(bits)]
                        summary.update(changed=int(np.count_nonzero(prior!=bits)),
                            relaxed=int(np.count_nonzero((prior==0)&(bits==1))))
                item=dict(id=i,graphHit=hit,build=delay,elapsed=scale(time.perf_counter()-t),ground=summary)
            except ValueError as ex:item=dict(id=i,blocked=str(ex)[:140])
            state['rows'].append(item)
            state.update(after=metrics(),bytes=sum(q.stat().st_size for q in BASE.glob('*.npz')))
            if state['after']['bytes']>BUDGET or state['bytes']>LIMIT:raise RuntimeError('Geometry capacity')
            write(dest,state)
            print('GRID',i,item.get('build'),item.get('elapsed'),item.get('ground',{}).get('changed'),item.get('blocked'),flush=True)
            del item
    state.update(complete=True,seconds=scale(time.perf_counter()-tic))
    write(dest,state)

if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    cv2.setNumThreads(1)
    survey(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]))
