"""Prospective test of a frozen contour threshold on ten additional pavement positions."""
from alignment import *
from coverage_capture import browse,openpage,grab,sync_playwright,MODES
from routes import scenarios,make_nodes,CENTERS
import tempfile,random
def guarded(model,frames):
 measures=[]
 def gate(mesh,raw,info,bear,hits):
  eye=np.median([p['eye'] for p in hits],axis=0);yaw=hits[0]['yaw']
  q=[]
  for k,a in bear.items():
   v=support(mesh,decode_world_frame(raw[k],detailed=True,max_width=640),eye,yaw+a,info['pitch'])
   if v is not None:q.append(v)
  measures.append(q)
  return len(q)>=6 and float(np.median(q))>.25 and sum(v>.08 for v in q)>=5
 r=locate(model,frames,gate)
 r['checks']=measures
 return r
def generate():
 rng=random.Random(74102251)
 data=scenarios();jobs=[]
 from sector_index import INDEX
 cameras=np.load(INDEX/'cameras.npy')
 for t,(item,(x,y)) in enumerate(zip(data,CENTERS,strict=True)):
  found=None
  for _ in range(120):
   from urllib.request import urlopen
   u=x+rng.uniform(-106,106);v=y+rng.uniform(-106,106)
   if np.min(np.linalg.norm(cameras[:,:2]-[u,v],axis=1))<5:continue
   levels=json.load(urlopen(f'http://127.0.0.1:8937/api/levels?mode=walk&surface=pavement&x={u}&y={v}',timeout=6))['levels']
   if len(levels)==1:
    found=[u,v,levels[0]];break
  if found is None:
   from sector_index import RINGS
   e=np.load(RINGS/'eyes.npy',mmap_mode='r')[read(RINGS/'index.json')['drive']:]
   nearby=e[np.max(abs(e[:,:2]-[x,y]),axis=1)<=106]
   for idx in rng.sample(range(len(nearby)),len(nearby)):
    pt=nearby[idx]
    if np.min(np.linalg.norm(cameras[:,:2]-pt[:2],axis=1))<5:continue
    valid=make_nodes([pt])
    if valid:found=valid[0];break
   if found is None:found=nearby[rng.randrange(len(nearby))].tolist();found[2]-=1.55;item['source']='walk-grid-unverified'
   else:item['source']='walk-grid-pavement'
  item['cases']=[dict(id=item['id']+'-new',start=found,heading=0.,pitch=-.04)]
  jobs.append(dict(id='new-'+item['id'],seed=0,mode=MODES[t%4],pitch=-.04,area=item['id'],rotation=rng.uniform(-3.14,3.14)))
 return data,jobs
def main():
 data,jobs=generate()
 result=dict(seed=74102251,threshold=.25,rows=[])
 m=SourceBlockLocator(INDEX,REV,201.)
 with tempfile.TemporaryDirectory(dir=TEMP,prefix='fresh-',ignore_cleanup_errors=True) as temp,sync_playwright() as pw:
  ctx=browse(pw,temp)
  try:
   ctx.route('**/scenarios.json',lambda r:r.fulfill(json=data))
   p=openpage(ctx)
   for j,item in zip(jobs,data,strict=True):
    t=time.perf_counter();truth,frames=grab(p,j);truth['captureSec']=round(time.perf_counter()-t,3)
    assert math.dist(truth['pos'][:2],item['cases'][0]['start'][:2])<.01
    truth['startSource']=item.get('source','sampled-pavement')
    raw=evaluate(m,frames,guarded)
    row=score(raw,truth,m);row.update(checks=raw.get('checks'),evidence=truth)
    print(row['id'],row['weather'],row['nearest'],row['reason'],row.get('err'),row['seconds'],flush=True)
    result['rows'].append(row)
    write(RES/'summary-fresh.json',result)
  finally:ctx.close()
if __name__=='__main__':main()
