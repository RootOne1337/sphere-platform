"""Use five verified material splits from the archived map, in memory and read-only."""
from Field.sa_resident import WorldRays,sc,mesh,rgba,closing,cv2,np,json,gzip
from Field import RUN,read,digest,REV
from collections import Counter
import sqlite3

FOLDER=RUN/'pack-split-materials'
REPORT=FOLDER/'repair-report.json'
PACK=FOLDER/'detail-scene.sqlite'

def triangles(blob):
    # Compare every oriented triangle including all UV values. The repair may only
    # regroup faces by texture. Sharing the same placement revision is insufficient.
    parts=sc.mesh_primitives(gzip.decompress(blob))
    surface=Counter()
    for vertices,uv,faces,_ in parts:
        surface.update(row.tobytes()for row in np.column_stack((vertices,uv))[faces])
    return surface,parts

def apply_splits(db):
    spec=read(REPORT)
    if spec['placementRevision']!=REV:raise ValueError('Different map revision')
    info=spec['repaired']
    if not 0<len(info)<=20:raise ValueError('Unexpected number of material changes')
    # Both files are read-only. The TEMP views and small downsampled textures
    # belong to this connection only. They disappear when loading finishes.
    db.execute('pragma temp_store=MEMORY')
    db.execute('create temp table fixed_model(id integer primary key,name text,triangles integer,glb blob)')
    db.execute('create temp table fixed_texture(key text primary key,png blob)')
    added=set();rebound=[]
    with closing(sqlite3.connect(PACK.as_uri()+'?mode=ro&immutable=1',uri=True))as other:
        meta=json.loads(other.execute('select value from meta').fetchone()[0])
        if meta['revision']!=REV or meta['binMeshMaterialRepairs']!=len(info):raise ValueError('Mismatched repair report')
        if spec['modelsAudited']!=db.execute('select count(*)from main.model').fetchone()[0]:raise ValueError('Different inventory')
        for name,facts in sorted(info.items()):
            mid,n,source=db.execute('select id,triangles,glb from main.model where name=?',(name,)).fetchone()
            key,m,target=other.execute('select id,triangles,glb from model where name=?',(name,)).fetchone()
            if key!=mid or n!=m or n!=facts['triangles']:raise ValueError('Different model')
            before,old=triangles(source);after,new=triangles(target)
            if before!=after or sum(before.values())!=n:raise ValueError('Geometry or UV change in '+name)
            if (len(old),len(new))!=(facts['primitivesBefore'],facts['primitivesAfter']):raise ValueError('Unexpected material groups')
            db.execute('insert into fixed_model values(?,?,?,?)',(mid,name,n,target))
            for _,_,_,texture in new:
                if texture in added or db.execute('select 1 from main.texture where key=?',(texture,)).fetchone():continue
                blob=other.execute('select png from texture where key=?',(texture,)).fetchone()[0]
                pixels=rgba(blob,1024)
                size=max(pixels.shape[:2])
                if size>256:
                    shape=tuple(max(1,round(v*256/size))for v in pixels.shape[1::-1])
                    if len(shape)!=2:raise ValueError('Texture shape')
                    small=cv2.resize(pixels,shape,interpolation=cv2.INTER_AREA)
                    ok,raw=cv2.imencode('.png',cv2.cvtColor(small,cv2.COLOR_RGBA2BGRA),[cv2.IMWRITE_PNG_COMPRESSION,1])
                    if not ok:raise RuntimeError('No material image')
                    blob=raw.tobytes()
                db.execute('insert into fixed_texture values(?,?)',(texture,blob))
                added.add(texture)
            rebound.append(dict(model=mid,name=name,faces=n,before=len(old),after=len(new)))
    db.execute('create temp view model as select id,name,triangles,glb from main.model where id not in(select id from fixed_model) union all select * from fixed_model')
    db.execute('create temp view texture as select key,png from main.texture union all select key,png from fixed_texture')
    return dict(models=rebound,extra=len(added),report=digest(REPORT),faces=sum(x['faces']for x in rebound))

class SplitRays(WorldRays):
    def load(self,db,bounds):
        self.repairs=apply_splits(db)
        super().load(db,bounds)
