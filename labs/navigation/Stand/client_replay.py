"""Evaluate preserved real camera captures without using logged positions or joining discontinuous views."""
from coverage_run import *
from zipfile import ZipFile
from scripts.pilot.world_map_lab.live_destination import decode_world_frame
def window(m,raw):
 if len(raw)<4:return {'frames':len(raw),'reason':'under_four','accepted':False}
 r=evaluate(m,raw)
 return dict(frames=len(raw),seconds=r['wall'],accepted=r['accepted'],fixes=len(r['fixes']),gap=r.get('gap'),reason=r.get('reason') or ('consensus' if r['accepted'] else 'insufficient_consensus'))
def service():
 if '--sectors' in sys.argv:
  from sector_index import INDEX,REV
  m=SourceBlockLocator(INDEX,REV,201.)
  out=RES/'summary-replay-sectors.json'
 else:
  m=model()
  out=RES/'summary-replay.json'
 rows=[]
 source=RUN/'live-preflight/3019-search-replay'
 profiles=read(STAND/'outdoor-appearance.json')['profiles']
 files=[source/profiles[k]['source'] for k in ('day','night')]
 files+=sorted(source.rglob('clinic-walk*.webm'))[:1]+[source/'production-current-68-070528/live-68m.webm']
 files+=sorted(source.rglob('walk-batyrevo-live*.webm'))[:1]
 for n,path in enumerate(files):
  item=dict(kind='video',id='V'+str(n+1),windows=[])
  if not path.is_file():item.update(failure='missing');rows.append(item);continue
  item['sha256']=digest(path)
  if n<2:assert item['sha256']==profiles[['day','night'][n]]['sha256']
  cap=cv2.VideoCapture(str(path),cv2.CAP_FFMPEG)
  try:
   if not cap.isOpened():item.update(failure='decoder');rows.append(item);continue
   fps=cap.get(cv2.CAP_PROP_FPS);item['fps']=fps
   item['size']=[int(cap.get(v)) for v in (cv2.CAP_PROP_FRAME_WIDTH,cv2.CAP_PROP_FRAME_HEIGHT)]
   raw=[];at=0;decoded=0
   while len(raw)<16 and decoded<1100:
    ok,im=cap.read()
    if not ok:break
    decoded+=1
    elapsed=cap.get(cv2.CAP_PROP_POS_MSEC)/1000
    if elapsed<=0:elapsed=decoded/max(fps,1)
    if elapsed<at:continue
    at=elapsed+.62
    raw.append(cv2.imencode('.jpg',im,[cv2.IMWRITE_JPEG_QUALITY,94])[1].tobytes())
   item['decoded']=decoded
   for i in range(0,len(raw),8):item['windows'].append(window(m,raw[i:i+8]))
  finally:cap.release()
  rows.append(item);write(out,rows)
  print(item['id'],item.get('decoded'),[x.get('reason') for x in item['windows']],flush=True)
 archive=RESULTS/'2026-11-22-live-destination/sessions/walk-frame-samples'
 for path in sorted(archive.glob('*.zip')):
  clips=[]
  with ZipFile(path) as z:
   manifest=json.loads(z.read('frames.json'))
   assert manifest['mapRevision']==read(NET/'journey/route.json')['revision']
   for i,row in enumerate(manifest['frames']):
    if not i or not 0<row['mediaTime']-prev['mediaTime']<=8 or row['stage']!=prev['stage']:clips.append([])
    clips[-1].append(z.read(row['file']));prev=row
  item=dict(kind='archive',id=path.stem[-24:-18],sha256=digest(path),windows=[window(m,raw) for raw in clips])
  rows.append(item);write(out,rows)
  print(item['id'],[x.get('reason') for x in item['windows']],flush=True)
if __name__=='__main__':service()
