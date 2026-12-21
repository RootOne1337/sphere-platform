"""Score immutable, independently captured inputs. No archive history or prior station hints."""
from paths_mobile import *
from ring_cross import SourceBlockLocator,test,cv2,np,math,angle
import hashlib,gc
from coverage_capture import OUT,RES
def model():
 meta=read(REF/'eleven-cells/index.json')
 return SourceBlockLocator(REF/'eleven-cells',meta['revision'],201.)
def evaluate(m,frames,fn=test):
 m.cache.clear()
 cv2.setRNGSeed(1123)
 t=time.perf_counter()
 try:r=fn(m,frames)
 except ValueError as ex:r=dict(accepted=False,reason=str(ex)[:90],fixes=[])
 r['wall']=round(time.perf_counter()-t,4)
 return r
def score(r,truth,m):
 true=truth['pos'];yaw=truth['yaw']
 d=dict(id=truth['id'],sector=truth['area'],weather=truth['mode'],models=truth['models'],capture=truth['captureSec'],nearest=round(float(np.linalg.norm(m.cameras-true,axis=1).min()),2),
 accepted=bool(r.get('accepted')),seconds=r['wall'],fixes=len(r.get('fixes',[])),reason=r.get('reason') or ('accepted' if r.get('accepted') else 'insufficient_consensus'))
 if r.get('top'):d['nearestCandidate']=round(min(math.dist(true,c) for c in r['top']),2)
 if d['accepted']:
  pos=np.median([p['eye'] for p in r['fixes']],axis=0)
  d.update(err=round(math.dist(pos,true),4),angle=round(abs(math.degrees(angle(r['fixes'][0]['yaw']-yaw))),3))
  d['correct']=d['err']<=2 and d['angle']<=5
  d['fast']=d['correct'] and d['seconds']<=10
 return d
def run():
 started=time.perf_counter();m=model();meta=dict(load=round(time.perf_counter()-started,3),index=m.signature,views=8,resolution=[1920,1080],radius=960,history=False)
 save=RES/'summary-cold.json'
 rows=read(save)['rows'] if save.exists() else []
 done={x['id'] for x in rows}
 for item in read(RES/'capture-plan.json'):
  k=item['id'];d=OUT/k
  if k in done:continue
  for _ in range(120):
   if (d/'truth.json').exists() or (d/'failure.json').exists():break
   time.sleep(1)
  if not (d/'truth.json').is_file():print('capture missing',k,flush=True);continue
  frames=[(d/f'{n}.jpg').read_bytes() for n in range(8)]
  raw=evaluate(m,frames)
  truth=read(d/'truth.json')
  assert truth['hashes']==[hashlib.sha256(b).hexdigest() for b in frames] and truth['size']==[1920,1080] and truth['radius']==960
  row=score(raw,truth,m);rows.append(row)
  print(k,row['nearest'],row.get('nearestCandidate'),row['fixes'],row.get('err'),row['seconds'],flush=True)
  write(save,dict(meta=meta,rows=rows));gc.collect()
if __name__=='__main__':run()
