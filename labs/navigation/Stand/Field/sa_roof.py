"""Audit the near facade from the last frame of the daylight trial. No mesh or texture exports."""
from Field.sa_parity import *
from Field.sa_profile import LEGACY_IDE,NATIVE
from Field.surfaces import scene_db
from Field.ray_bank import sc
from Field.sa_vision import native_f
from scripts.pilot.world_map_lab.ariane_geometry import instance_parts
from contextlib import closing
import gzip,hashlib

def faces(v):
    return sorted(tuple(sorted(tuple(x)for x in q))for q in v)

def roof():
    p=NATIVE/'pilot-g-12-1.json'
    shot=read(p)['skeleton'][-1]
    eye=np.array(shot[13:16])
    yaw=math.atan2(shot[17],shot[16]);pitch=math.asin(shot[18])
    scene=sc.Scene([eye[0]-.1,eye[0]+.1,eye[1]-.1,eye[1]+.1],track_instances=True)
    pixels=np.array([(420,v)for v in [63,70,78,98,160,197]]+[(32,136),(550,120)])
    rays=sc.view_rays(800,450,native_f(800),yaw,pitch).reshape(450,800,3)[pixels[:,1],pixels[:,0]].copy()
    hits=scene.scene.run(np.repeat(eye[None].astype('f'),len(rays),axis=0),rays,output=1)
    instances=set();modelIds=set();z=[]
    for d,j in zip(hits['tfar'],hits['primID']):
        if j<0:continue
        row=scene.instance_rows[np.searchsorted(scene.instance_ends,j,'right')]
        instances.add(row[-1]);modelIds.add(row[0]);z.append(float(d))
    if len(modelIds)!=1 or instances!={3932,3933}:raise ValueError('Different building')
    with closing(scene_db())as db:
        name,mesh=db.execute('select name,glb from model where id=?',(modelIds.pop(),)).fetchone()
        pos=db.execute('select x,y,z from instance where id in (3932,3933) order by id').fetchall()
    parts=list(sc.mesh_primitives(gzip.decompress(mesh)))
    atlas=np.concatenate([v[f]for v,uv,f,key_ in parts])
    sys.path.insert(0,str(NET.parent.parent/'DragonFF'))
    files=[img_directory(q)[name+'.dff']for q in BANK.glob('brvis*.img')if name+'.dff'in img_directory(q)]
    if len(files)!=1:raise ValueError('Ambiguous building')
    file,offset,n=files[0]
    with file.open('rb') as fd:
        fd.seek(offset);blob=fd.read(n)
    v,obj=next(instance_parts(blob,'objs'))
    tris=v[[[t.a,t.b,t.c]for t in obj.triangles]]
    if faces(tris)!=faces(atlas):raise ValueError('Geometry differs')
    top=tris[np.min(tris[:,:,2],axis=1)>v[:,2].max()-1.05]
    a=np.cross(top[:,1]-top[:,0],top[:,2]-top[:,0])[:,2]*.5
    i=int(name[1:]);model,distance,_=defs(ROOT.rglob('*.ide'))[0][i]
    original=next(d for m,w,x,h,d,k,u in live(LEGACY_IDE)if m==i)
    profile=next(d for m,w,x,h,d,k,u in live()if m==i)
    source=set(tuple(x[:3])for idx,w,x,_,label in placements()if idx==i and not w and label==model)
    active=set(struct.pack('<3f',*x[:3])for mid,w,x,*_ in live()if mid==i and not w)
    if not set(pos)<=source or not all(struct.pack('<3f',*q)in active for q in pos):raise ValueError('Wrong placement')
    if distance!=profile:raise ValueError('Distance changed')
    record=dict(shot=digest(p),t=shot[0],facade=name,instances=sorted(instances),positions=pos,
        depthMetres=scale(z[0]),modelMobile=model,previousDistance=original,distance=profile,
        sha256=hashlib.sha256(blob).hexdigest(),triangles=len(tris),vertices=len(v),atlasMatches=True,
        upperTriangles=len(top),horizontalArea=scale(a[a>0].sum()),verticalSpan=scale(np.ptp(top[:,:,2])),
        limits='Direct geometry equality is between lab DFF and lookup GLB. The Android table confirms identity, placement and distance, not triangle-level equivalence or identical lighting.')
    save('sa-roof',record)
    print(record)
if __name__=='__main__':roof()
