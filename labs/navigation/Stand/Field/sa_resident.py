"""Warm full-map ray queries, with bounded memory. Restrict source geometry to the supplied map."""
from Field.sa_instance import *
import cv2
from itertools import groupby
from scipy.spatial.transform import Rotation
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

def resident():
    return round(psutil.Process().memory_info().rss/2**20)

def check_memory(baseline,margin=5.5):
    if resident()-baseline>5324 or psutil.virtual_memory().available<margin*2**30:
        raise MemoryError('Map memory guard')

def mesh(parts):
    vertices=[];indices=[];uv=[];materials=[]
    n=0;last=0;offset=0
    for xyz,coords,faces,key in parts:
        ptr=xyz.ctypes.data
        if ptr!=last:
            vertices.append(xyz);offset=n;n+=len(xyz);last=ptr
        if faces.size and faces.max()>=len(xyz):raise ValueError('Bad geometry')
        indices.append(faces.astype('i4')+offset)
        uv.append(coords[faces])
        materials.append((key,len(faces)))
    return np.vstack(vertices),np.vstack(indices),np.vstack(uv),materials

def rgba(blob,limit):
    p=cv2.imdecode(np.frombuffer(blob,'u1'),cv2.IMREAD_UNCHANGED)
    if p is None:raise ValueError('Missing colour')
    if p.ndim==2:p=cv2.cvtColor(p,cv2.COLOR_GRAY2RGBA)
    else:p=cv2.cvtColor(p,cv2.COLOR_BGR2RGBA if p.shape[2]==3 else cv2.COLOR_BGRA2RGBA)
    if max(p.shape[:2])>limit:raise ValueError('Unexpected source size')
    return p

class WorldRays(Instances):
    view=sc.Scene.view
    def __init__(self,bounds=None,threads=6):
        self.before=resident();started=time.perf_counter()
        if bounds is None and psutil.virtual_memory().available<9*2**30:raise MemoryError('Cold-start memory guard')
        verify()
        super().__init__()
        self.workers=ThreadPoolExecutor(max_workers=threads)
        self.threads=threads
        try:
            with closing(scene_db())as db:self.load(db,bounds)
            self.commit();check_memory(self.before)
            self.metrics.update(seconds=scale(time.perf_counter()-started),memoryMiB=resident()-self.before)
            print('rays ready',self.metrics,flush=True)
        except Exception:
            self.close()
            raise
    def close(self):
        if hasattr(self,'workers'):self.workers.shutdown(wait=True)
        super().close()
    def load(self,db,bounds):
        meta=json.loads(db.execute('select value from meta').fetchone()[0])
        if meta['revision']!=REV:raise ValueError('Map version')
        sql='select i.model,i.x,i.y,i.z,i.qx,i.qy,i.qz,i.qw,i.id from instance i'
        args=()
        if bounds:
            sql+=' join spatial s on s.id=i.id where s.minx<? and s.maxx>? and s.miny<? and s.maxy>?'
            left,right,bottom,top=map(float,bounds)
            args=(right+160.,left-160.,top+160.,bottom-160.)
        items=db.execute(sql+' order by i.model,i.id',args).fetchall()
        counts=dict(db.execute('select id,triangles from model'))
        unique=sum(counts[k]for k in set(r[0]for r in items))
        if not 0<unique<=22_000_000 or len(items)>110000:raise ValueError('Unexpected scene size')
        data=np.asarray(items)
        matrices=Rotation.from_quat(data[:,4:8]).as_matrix()
        self.lamp=np.ascontiguousarray(matrices.transpose(0,2,1)@[-.32,.48,.82],dtype='f')
        self.axis=matrices[:,2,:].copy().astype('f')
        positions=np.concatenate([matrices,data[:,1:4,None]],axis=2).astype('f')
        self.model=data[:,0].astype('i4')
        self.ids=data[:,8].astype('i4')
        self.start=np.zeros((len(data)+1,2),'i4')
        self.uv=np.empty((unique,3,2),'f')
        self.material=np.empty(unique,'u2')
        keys={};k=0;start=0;placed=0
        for seq,(model,group)in enumerate(groupby(items,key=lambda q:q[0])):
            end=k+sum(1 for _ in group)
            blob=db.execute('select glb from model where id=?',(model,)).fetchone()[0]
            xyz,faces,coords,mats=mesh(sc.mesh_primitives(gzip.decompress(blob)))
            length=len(faces)
            if length!=counts[model]or not np.isfinite(coords).all():raise ValueError('Mesh size')
            self.add(xyz,faces,positions[k:end],k)
            self.start[k:end,:]=[start,length]
            self.uv[start:start+length]=coords
            placed+=length*(end-k)
            for key,amount in mats:
                self.material[start:start+amount]=keys.setdefault(key,len(keys))
                start+=amount
            k=end
            if seq%600==0:check_memory(self.before)
            if seq and seq%2500==0:print('mapped',seq,placed,resident()-self.before,flush=True)
        self.start[-1]=[start,0]
        if start!=unique or k!=len(items)or len(keys)>10000:raise ValueError('Incomplete map')
        # A first pass over PNG headers lets us allocate once and never duplicate the full set.
        sizes={}
        for key,header in db.execute('select key,substr(png,1,24)from texture'):
            if key not in keys:continue
            if header[:8]!=b'\x89PNG\r\n\x1a\n':raise ValueError('Unexpected image')
            sizes[key]=np.frombuffer(header[16:],'>u4').astype('i4')
        self.keys=list(keys)
        self.sizes=np.array([sizes[key]for key in self.keys],'i4')
        if self.sizes.min()<1 or self.sizes.max()>256:raise ValueError('Bad texture sizes')
        total=np.cumsum(np.prod(self.sizes,axis=1,dtype='i8'))
        if total[-1]*4>1800*2**20:raise MemoryError('Texture budget')
        self.offsets=np.r_[np.int64(0),total[:-1]]
        self.texels=np.empty((total[-1],4),'u1')
        for k in range(0,len(self.keys),64):
            check_memory(self.before)
            chunks=[db.execute('select png from texture where key=?',(key,)).fetchone()[0]for key in self.keys[k:k+64]]
            for j,image in enumerate(self.workers.map(lambda data:rgba(data,256),chunks),k):
                if list(image.shape[:2])!=self.sizes[j,::-1].tolist():raise ValueError('Image shape')
                self.texels[self.offsets[j]:total[j]]=image.reshape(-1,4)
        self.metrics=dict(distinct=unique,placed=placed,models=len(set(self.model)),instances=len(data),textures=len(keys),
                          textureMiB=round(self.texels.nbytes/2**20),revision=REV)
    def trace(self,origins,rays):
        origins,rays=(np.ascontiguousarray(a,'f')for a in (origins,rays))
        if origins.shape!=rays.shape or rays.ndim!=2 or rays.shape[1]!=3 or not self.root:raise ValueError('Bad ray request')
        n=len(rays)
        if n>5_000_000:raise ValueError('Excessive batch')
        if n<30000 or self.threads==1:return cast(self,origins,rays)
        block=max(12000,min(72000,math.ceil(n/self.threads)))
        pieces=[self.workers.submit(cast,self,origins[k:k+block],rays[k:k+block])for k in range(0,n,block)]
        return tuple(map(np.concatenate,zip(*(t.result()for t in pieces))))
    def sample(self,origins,rays,*,weather='day'):
        if weather!='day':raise ValueError('Only the day reference is calibrated')
        return self.trace(origins,rays)[:2]

def check(full=False):
    from Field.sa_session import NATIVE
    from Field.context import directions
    names=['delivery-f','mix-j','journey-f']if full else ['delivery-f']
    points=[np.array(read(NATIVE/f'{k}.json')['skeleton'][125][13:16],'f')for k in names]
    def box(p):return (p[0]-30.,p[0]+30.,p[1]-30.,p[1]+30.)
    with closing(WorldRays(None if full else box(points[0])))as engine:
        ray=directions(np.arange(896)*math.tau/896,np.linspace(.40,-.98,220)).reshape(-1,3)
        rows=[]
        for name,p in zip(names,points):
            reference=sc.Scene(box(p),REV,texture_limit=256)
            origin=np.broadcast_to(p,ray.shape)
            a,b=reference.sample(origin,ray)
            tic=time.perf_counter();c,d=engine.sample(origin,ray);dur=time.perf_counter()-tic
            item=dict(id=name,samples=len(d),rgb1=scale((np.abs(a.astype('i4')-c).max(1)<=1).mean()),
                      depth1cm=scale((abs(b-d)<=.01).mean()),sameVisible=scale(((b>0)==(d>0)).mean()),seconds=scale(dur))
            print(item,flush=True)
            if item['depth1cm']<.92 or item['rgb1']<.86:raise ValueError('Visibility diverged')
            rows.append(item)
        if full:save('sa-instance-test',dict(cases=rows,stats=engine.metrics,source=digest(Path(__file__))))
if __name__=='__main__':check('--full'in sys.argv)
