"""Conservative centreline and torso clearance against local COL3 oriented boxes.
This supplements the walking mesh. It does not replace mesh, dynamic or head clearance tests.
"""
from Field import *
from scripts.pilot.world_map_lab.native_collisions import img_directory
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation
from functools import lru_cache
import sqlite3,struct,hashlib
from contextlib import closing

def collision_table(bank):
    result={};root=hashlib.sha256();count=0;triangles=0;spheres=0
    for name,(path,t,size) in sorted(img_directory(bank/'brw10.img').items()):
        if not name.startswith('br_coll_')or not name.endswith('.col'):continue
        with path.open('rb') as f:f.seek(t);data=f.read(size)
        if len(data)!=size:raise ValueError('Short collision bank')
        root.update(data)
        i=0
        while i+32<=size and data[i:i+3]==b'COL':
            magic,n,raw,mid=struct.unpack_from('<4sI22sH',data,i)
            end=i+n+8
            if magic!=b'COL3'or n+8<120 or end>size:raise ValueError('Unsupported collision data')
            key=raw.split(b'\0')[0].decode('ascii').lower()
            a,b,c=struct.unpack_from('<3H',data,i+72);count+=1;spheres+=a;triangles+=c
            if key in result:raise ValueError('Duplicate collision entry')
            if b:
                first=i+4+struct.unpack_from('<I',data,i+88)[0]
                if first<i+120 or first+28*b>end:raise ValueError('Bad box index')
                boxes=np.ndarray((b,2,3),'<f4',buffer=data,offset=first,strides=(28,12,4)).astype('d')
                if not np.isfinite(boxes).all()or (boxes[:,0]>boxes[:,1]).any():raise ValueError('Bad collision bounds')
            else:boxes=None
            result[key]=(boxes,mid)
            i=end
        if data[i:].strip(b'\0'):raise ValueError('Unhandled collision data')
    if not result:raise ValueError('Missing collision data')
    return result,dict(sha256=root.hexdigest(),models=count,triangles=triangles,spheres=spheres)

class Solids:
    def __init__(self):
        started=time.perf_counter()
        from Field.sa_inputs import SOURCE_GAME
        table,info=collision_table(SOURCE_GAME/'data/maps/brworld')
        with closing(sqlite3.connect((NET/'detail-scene.sqlite').as_uri()+'?mode=ro&immutable=1',uri=True))as db:
            if json.loads(db.execute('select value from meta').fetchone()[0])['revision']!=REV:raise ValueError('Different map revision')
            rows=db.execute('select i.id,m.name,i.x,i.y,i.z,i.qx,i.qy,i.qz,i.qw from instance i join model m on i.model=m.id order by i.id').fetchall()
        found=[a for a in rows if a[1]in table]
        used=[a for a in found if table[a[1]][0] is not None]
        xyz=np.asarray([r[2:]for r in used])
        rot=Rotation.from_quat(xyz[:,3:]).as_matrix()
        self.lookup=[(r[1],int(r[0]),table[r[1]][1])for r in used]
        parts=[table[r[1]][0]for r in used]
        sizes=np.array(list(map(len,parts)))
        self.source=np.repeat(np.arange(len(used)),sizes)
        self.index=np.arange(self.source.size)-np.repeat(np.cumsum(sizes)-sizes,sizes)
        boxes=np.concatenate(parts)
        self.frame=rot[self.source]
        self.center=xyz[self.source,:3]+np.einsum('ijk,ik->ij',self.frame,boxes.mean(1))
        self.radius=.5*(boxes[:,1]-boxes[:,0])
        self.up=abs(self.frame[:,2,:])
        self.xy=np.sqrt(np.maximum(0.,1.-self.up**2))
        extent=np.linalg.norm(self.radius[:,:],axis=1)
        self.bins=[]
        low=0.
        for limit in (2.,6.,14.,30.,70.,210.):
            group=np.flatnonzero((extent<=limit)&(extent>low))
            low=limit
            if len(group):self.bins.append((limit,group,cKDTree(self.center[group,:2])))
        if extent.max()>low:raise ValueError('Oversized static volume')
        info.update(revision=REV,placements=len(rows),withModel=len(found),missing=len(rows)-len(found),
          withBoxes=len(used),boxes=len(boxes),zero=int((extent==0).sum()),init=scale(time.perf_counter()-started))
        self.info=info

    def overlaps(self,points,*,width=.255,bottom=.30,top=1.71):
        """Conservative continuous sweep. The path is never inferred from the engine."""
        p=np.asarray(points,dtype='d')
        if p.ndim!=2 or p.shape[1]!=3 or len(p)<1 or not np.isfinite(p).all():raise ValueError('Expected finite coordinates')
        if not 0<=width<=2 or not 0<=bottom<=top<=5:raise ValueError('Invalid collision envelope')
        p=p.copy();p[:,2]+=(bottom+top)/2
        if len(p)==1:p=np.repeat(p,2,axis=0)
        step=np.diff(p,axis=0)
        dist=np.linalg.norm(step[:,:2],axis=1)
        if dist.max()>48.:raise ValueError('Densify the path to at most 48 m per segment')
        mid=(p[:-1,:2]+p[1:,:2])*.5
        for offset in range(0,len(step),768):
            j=slice(offset,offset+768)
            for limit,group,tree in self.bins:
                ids=tree.query_ball_point(mid[j],limit+width+dist[j]*.5)
                k=np.fromiter(map(len,ids),dtype='i4')
                if not k.any():continue
                ii=np.repeat(np.arange(len(ids)),k)+offset
                b=group[np.fromiter((i for sub in ids for i in sub),dtype='i4',count=int(k.sum()))]
                a=np.einsum('ji,jik->jk',p[ii]-self.center[b],self.frame[b])
                v=np.einsum('ji,jik->jk',step[ii],self.frame[b])
                r=self.radius[b]+self.xy[b]*width+self.up[b]*((top-bottom)/2)
                lo=-r-a;hi=r-a
                flat=abs(v)<1.e-10
                valid=~(flat&((lo>0)|(hi<0))).any(1)
                v[flat]=1.
                l,h=lo/v,hi/v
                enter=np.maximum(0.,np.where(flat,-np.inf,np.minimum(l,h)).max(1))
                leave=np.minimum(1.,np.where(flat,np.inf,np.maximum(l,h)).min(1))
                q=np.flatnonzero(valid&(leave>=enter))
                if len(q):yield ii[q],b[q],enter[q],leave[q]
    def blocked(self,points,**kwargs):
        return next(self.overlaps(points,**kwargs),None)is not None
    def audit(self,points,**kwargs):
        events={}
        hits=set();pairs=0
        for t,b,lo,hi in self.overlaps(points,**kwargs):
            pairs+=len(t)
            for seg,j,f,u in zip(t,b,lo,hi):
                hits.add(int(seg))
                k=int(j)
                if k not in events:events[k]=(int(seg),float(f))
        def explain(k):
            model,inst,mid=self.lookup[self.source[k]]
            s,f=events[k]
            return dict(index=s,fraction=scale(f),instance=inst,model=model,gameId=mid,box=int(self.index[k]))
        return dict(intersections=pairs,segments=len(hits),boxes=len(events),
                    examples=[explain(q)for q in sorted(events,key=events.get)[:10]])
    def require(self,path,**options):
        if self.blocked(path,**options):raise ValueError('Physical obstacle in route '+str(self.audit(path,**options)['examples'][:1]))

@lru_cache(maxsize=1)
def volumes():return Solids()
