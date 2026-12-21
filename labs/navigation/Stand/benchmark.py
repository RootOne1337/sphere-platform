"""Cold poses against a geometry-only district index. Truth is opened only after localization."""
from coverage_run import *
from sector_index import INDEX,REV
def run():
 for _ in range(300):
  if (INDEX/'index.json').exists():break
  time.sleep(1)
 started=time.perf_counter();m=SourceBlockLocator(INDEX,REV,201.)
 meta=dict(load=round(time.perf_counter()-started,3),index=m.signature,views=8,resolution=[1920,1080],radius=960,history=False)
 save=RES/'summary-sectors.json'
 rows=[]
 if save.exists():
  old=read(save);assert old['meta']['index']==m.signature
  rows=old['rows'];meta=old['meta']
 done={x['id'] for x in rows}
 for item in read(RES/'capture-plan.json')+read(RES/'control-plan.json'):
  k=item['id'];d=OUT/k
  if k in done:continue
  for _ in range(120):
   if (d/'truth.json').exists() or (d/'failure.json').exists():break
   time.sleep(1)
  frames=[(d/f'{n}.jpg').read_bytes() for n in range(8)]
  raw=evaluate(m,frames)
  truth=read(d/'truth.json')
  assert truth['hashes']==[hashlib.sha256(b).hexdigest() for b in frames] and truth['size']==[1920,1080] and truth['radius']==960
  row=score(raw,truth,m);rows.append(row)
  print(k,row['nearest'],row.get('nearestCandidate'),row['fixes'],row.get('err'),row.get('angle'),row['seconds'],flush=True)
  write(save,dict(meta=meta,rows=rows));gc.collect()
if __name__=='__main__':run()
