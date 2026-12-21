"""Bounded renderer fixture. No pose estimates or tracker state are supplied to queries."""
from paths_mobile import *
from probe import browse,scene,preview
import tempfile,random,base64,shutil,hashlib
from playwright.sync_api import sync_playwright
from urllib.request import urlopen
RES=HOME/'results'
OUT=HOME/'temp/matrix'
if os.environ.get('SPHERE_RUN_ID'):
 import re
 batch=os.environ['SPHERE_RUN_ID']
 if not re.fullmatch(r'NAV-[0-9]{8}-[0-9]{6}',batch):raise RuntimeError('Invalid run ID')
 RES=RES/'batches'/batch
 if not RES.is_dir() or RES.resolve()!=RES:raise RuntimeError('Unexpected run directory')
 OUT=RES/'matrix'
OUT.mkdir(exist_ok=True)
MODES=['day','night','fog','mobile-slot']
def plan():
 a=json.load(urlopen('http://127.0.0.1:8937/scenarios.json',timeout=5))
 rng=random.Random(20261219)
 jobs=[]
 for row in a:
  starts=rng.sample(range(len(row['cases'])),4)
  for k,mode in enumerate(MODES):
   seed=starts[k]
   jobs.append(dict(id=row['id']+'-'+mode,area=row['id'],seed=seed,mode=mode,rotation=rng.uniform(-3.14,3.14),pitch=row['cases'][seed]['pitch']))
 return jobs
def openpage(ctx):
 p=ctx.new_page()
 scene(p,'http://127.0.0.1:8937/?detail=960')
 return p
def grab(p,j):
 p.locator('#area').select_option(j['area']);p.locator('#seed').fill(str(j['seed']))
 preview(p,j['mode'])
 meta=p.evaluate('appearancePreview')
 assert (meta['width'],meta['height'],meta['renderStats']['detailRadius'])==(1920,1080,960)
 r=p.evaluate("""j=>{
 const {assets:a,cameraCanvas:c}=window.inspectView(),k=a.camera;
 const pos=k.position.toArray(),yaw=j.rotation,imgs=[];
 for(let i=0;i<8;i++){
 a.draw([...pos,yaw-i*Math.PI/4,j.pitch]);imgs.push(c.toDataURL('image/jpeg',.94).split(',')[1])}
 return {pos,yaw,imgs}}""",j)
 frames=[base64.b64decode(b) for b in r.pop('imgs')]
 assert min(map(len,frames))>8000
 return dict(**j,**r,models=meta['renderStats']['models'],size=list((meta['width'],meta['height'])),radius=960,hashes=[hashlib.sha256(b).hexdigest() for b in frames]),frames
def holdout():
 first=read(RES/'capture-plan.json');jobs=[]
 rng=random.Random(277003)
 for row in json.load(urlopen('http://127.0.0.1:8937/scenarios.json',timeout=5)):
  seed,=set(range(len(row['cases'])))-{j['seed'] for j in first if j['area']==row['id']}
  yaw=rng.uniform(-3.14,3.14)
  for mode in MODES:
   jobs.append(dict(id='h-'+row['id']+'-'+mode,area=row['id'],seed=seed,mode=mode,rotation=yaw,pitch=row['cases'][seed]['pitch']))
 return jobs
def main():
 control='--holdout' in sys.argv
 jobs=holdout() if control else plan()
 write(RES/('control-plan.json' if control else 'capture-plan.json'),jobs)
 with tempfile.TemporaryDirectory(dir=TEMP,prefix='render-',ignore_cleanup_errors=True) as temp, sync_playwright() as pw:
  ctx=browse(pw,temp);p=None
  try:
   for idx,j in enumerate(jobs):
    d=OUT/j['id'];d.mkdir(exist_ok=True)
    if (d/'truth.json').exists():
     if not all((d/f'{n}.jpg').exists() for n in range(8)):
      raise RuntimeError('Retired batch. Use a new capture directory and result ID.')
     continue
    used=sum(q.stat().st_size for q in OUT.glob('*/*.jpg'))
    if used>420*2**20 or shutil.disk_usage(HOME).free<15*2**30:raise RuntimeError('Capture budget')
    t=time.perf_counter()
    for attempt in range(2):
     try:
      if p is None:p=openpage(ctx)
      truth,frames=grab(p,j)
      for n,b in enumerate(frames):(d/f'{n}.jpg').write_bytes(b)
      truth['captureSec']=round(time.perf_counter()-t,3)
      write(d/'truth.json',truth)
      if not control and idx%4==0:(RES/(j['area']+'.jpg')).write_bytes(frames[0])
      print(idx,j['id'],truth['models'],truth['captureSec'],flush=True)
      break
     except Exception as e:
      print(j['id'],type(e).__name__,str(e)[:160],flush=True)
      if p is not None:p.close()
      p=None
      if attempt:write(d/'failure.json',dict(id=j['id'],error=type(e).__name__))
  finally:ctx.close()
if __name__=='__main__':main()
