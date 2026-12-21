"""One compact SIFT bank per material, with a reverse index to reusable map objects.
Only descriptor words and map references are cached. No new texture copies.
"""
from Field import *
import sqlite3,gzip
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
import cv2
cv2.setNumThreads(1)
BASEFILE=NET/'detail-scene.sqlite'
LINKS=CACHE/'material-hierarchy.json'
CODES=CACHE/'material-words.npz'
def scene_db():
    return sqlite3.connect(BASEFILE.as_uri()+'?mode=ro&immutable=1',uri=True)
def source():
    return dict(rev=REV,size=BASEFILE.stat().st_size,mtime=BASEFILE.stat().st_mtime_ns)
def hierarchy(con):
    ids=[k for k, in con.execute('select key from texture order by key')]
    index={k:i for i,k in enumerate(ids)}
    mapped=[[]for i in ids];total=0
    for mid,blob in con.execute('select id,glb from model order by id'):
        b=gzip.decompress(blob)
        if b[:4]!=b'glTF':raise ValueError('Bad geometry')
        length=int.from_bytes(b[12:16],'little')
        model=json.loads(b[20:20+length])
        for im in model.get('images',[]):
            key=im['uri'].split('/')[-1].split('.')[0]
            m=index.get(key)
            if m is None:continue
            if mid not in mapped[m]:mapped[m].append(mid);total+=1
    print(len(ids),'materials',total,'references',flush=True)
    return dict(source=source(),keys=ids,models=mapped)

def encode(pair):
    key,blob=pair
    im=cv2.imdecode(np.frombuffer(blob,'u1'),cv2.IMREAD_GRAYSCALE)
    if im is None or min(im.shape)<18:return key,None
    m=max(im.shape)
    if m>448:im=cv2.resize(im,None,fx=448/m,fy=448/m,interpolation=cv2.INTER_AREA)
    h,w=im.shape
    if im.std()<2.5:return key,None
    g=cv2.createCLAHE(clipLimit=1.8,tileGridSize=(4,4)).apply(im)
    sift=cv2.SIFT_create(nfeatures=115,contrastThreshold=.013,nOctaveLayers=3,edgeThreshold=13)
    kp,desc=sift.detectAndCompute(g,None)
    if desc is None or len(kp)<3:return key,None
    points=np.array([[p.pt[0]/w,p.pt[1]/h,p.size/max(h,w),p.angle]for p in kp],dtype='f')
    a=np.sqrt(desc/(desc.sum(1,keepdims=True)+1.e-7))
    return key,(np.rint(a*255).astype('u1'),points)
def build():
    if any(p.resolve()!=p.absolute()or p.exists()for p in (LINKS,CODES)):raise ValueError('Cache exists or link')
    with closing(scene_db())as con:
        t=time.perf_counter();index=hierarchy(con)
        rows=con.execute('select key,png from texture order by key')
        positions=[];vectors=[];ids=[]
        with ThreadPoolExecutor(max_workers=3)as workers:
            j=0
            while items:=list(islice(rows,96)):
                for key,points in workers.map(encode,items):
                    if key!=index['keys'][j]:raise ValueError('Mismatch')
                    if points:
                        desc,kp=points
                        vectors.append(desc);positions.append(kp);ids.extend([j]*len(kp))
                    j+=1
                if j%960==0:print(j,len(ids),scale(time.perf_counter()-t),flush=True)
    if len(ids)*146>195*2**20:raise ValueError('Above storage budget')
    np.savez(CODES,vector=np.vstack(vectors),uv=np.vstack(positions),material=np.asarray(ids,dtype='u2'))
    index.update(count=len(ids),sha256=digest(CODES),seconds=scale(time.perf_counter()-t))
    write(LINKS,index)
    print(len(ids),CODES.stat().st_size,index['seconds'],flush=True)
if __name__=='__main__':build()
