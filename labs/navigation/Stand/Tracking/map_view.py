"""Only offline map geometry and a prior estimate are available here. No simulator state."""
import sys,os,time,math,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from paths_mobile import LAB, TEMP, NET, read
os.environ.update(OPENBLAS_NUM_THREADS='2',OMP_NUM_THREADS='2',MKL_NUM_THREADS='2')
sys.path[:0]=[str(LAB),str(TEMP.parent/'navigation-lab/packages'), 'D:/SphereRouteLabArtifacts/2026-11-27-batyrevo-metre-atlas']
import numpy as np, cv2
import scan_city as sc
sc.MAP=NET
REV=read(NET/'journey/route.json')['revision']
from scripts.pilot.world_map_lab.live_destination_atlas import Locator
cv2.setNumThreads(3)
def new_scene(eye):
 x,y=(math.floor(v/64)*64 for v in eye[:2])
 return sc.Scene((x,x+64,y,y+64),REV,texture_limit=384,track_instances=True)
def bank_at(eye):
 bank=Locator.__new__(Locator)
 bank.origin=np.array(eye)
 bank.trace=np.array([eye])
 bank.meta=dict(source='source-map-grid',independentScenery=True,coverageRadius=4.)
 return bank
def camera_matrix(f=201.):
 return np.array([[f,0.,319.5],[0.,f,179.5],[0.,0.,1.]])
if __name__=='__main__':
 t=time.perf_counter();s=new_scene([-235,913]);print('build',time.perf_counter()-t,s.counts)
 import sqlite3
 from paths_mobile import write
 root=Path(__file__).resolve().parent
 pts=read(root/'height-test.json')['changed']
 org=np.array([[p['x'],p['y'],100] for p in pts],np.float32); rays=np.array([[0,0,-1]]*len(pts),np.float32)
 hits=s.scene.run(org,rays,output=1)
 print(list(hits.keys()))
 with sqlite3.connect((sc.MAP/'detail-scene.sqlite').as_uri()+'?mode=ro&immutable=1',uri=True) as db:
  for i,p in enumerate(pts):
   a=np.searchsorted(s.instance_ends,hits['primID'][i],side='right')
   rec=s.instance_rows[a];p.update(model=db.execute('select name from model where id=?',(rec[0],)).fetchone()[0],instance=int(rec[-1]),surface=100-float(hits['tfar'][i]))
 print(pts);write(root/'vertical.json',pts)
 t=time.perf_counter();s=new_scene([-170,633]);print('build2',time.perf_counter()-t,s.counts)
 for i in range(2):
  t=time.perf_counter()
  rgb,d,r=s.view(np.array([-170.,634.,12.66]),1.26,-.035)
  print('view',time.perf_counter()-t,d.min(),d.max())
