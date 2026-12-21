"""One visual vote per sector plus structural and bearing checks. No station IDs or camera pose inputs."""
from capture import *
import numpy as np, cv2, math
from scripts.pilot.world_map_lab.visual_sweep import observed_views
from scripts.pilot.world_map_lab.source_block_locator import SourceBlockLocator
from scripts.pilot.world_map_lab.live_destination import decode_world_frame
cv2.setNumThreads(2)
def angle(v):return math.remainder(v,math.tau)
def test(model,raw):
 t=time.perf_counter()
 imgs=[cv2.cvtColor(cv2.imdecode(np.frombuffer(x,'uint8'),1),cv2.COLOR_BGR2RGB) for x in raw]
 _,info,masks=observed_views(imgs,201.,reconnect=True)
 bearing={int(k):math.radians(v) for k,v in zip(info['sourceIds'],info['relativeDeg'])}
 features=[];votes=[];roi=0
 for i,jpeg in enumerate(raw):
  gray=decode_world_frame(jpeg,detailed=True,max_width=960)
  coords=[];descs=[]
  for view in (gray,cv2.resize(gray,(640,360),interpolation=cv2.INTER_AREA)):
   keys,desc=model.det.detectAndCompute(view,None)
   if desc is None:continue
   uv=(np.float32([k.pt for k in keys])+.5)*(640/view.shape[1])-.5
   coords.append(uv);descs.append(desc)
  if not descs:continue
  desc=np.concatenate(descs);uv=np.concatenate(coords)
  hist={}
  model.rank(desc,hist)
  votes.append(hist['votes'])
  features.append((i,desc,uv))
  if i==0:roi=sum(bool(59<x<237 and 135<y<188) for x,y in uv)
 vote=np.array(votes)
 # Repetitions within a single view do not receive extra votes beyond that view's maximum.
 combined=vote.mean(0)
 order=np.argsort(-combined)
 candidates=[]
 for j in order:
  if all(np.linalg.norm(model.cameras[j]-model.cameras[k])>23 for k in candidates):candidates.append(int(j))
  if len(candidates)==6:break
 out=dict(views=len(raw),coverage=float(np.mean(masks)),gap=float(info['maxGapDeg']),firstFrameRoi=roi,
  top=[model.cameras[k].tolist() for k in candidates],rankingSec=time.perf_counter()-t)
 fixes=[]
 for i,desc,uv in features:
  if i not in bearing:continue
  support={}
  fit=model.verify(candidates[:3],desc,uv,{},support,{})
  if fit:
   fixes.append(dict(view=i,eye=fit['eye'],yaw=angle(fit['heading']-bearing[i]),points=fit['supports']))
  if len(fixes)>1 and any(abs(angle(bearing[x['view']]-bearing[fixes[0]['view']]))>1.3 for x in fixes[1:]):break
 agree=len(fixes)>1 and all(math.dist(x['eye'],fixes[0]['eye'])<1. and abs(angle(x['yaw']-fixes[0]['yaw']))<.06 for x in fixes[1:])
 separated=any(abs(angle(bearing[x['view']]-bearing[fixes[0]['view']]))>1.3 for x in fixes[1:])
 if agree:
  from refresh import new_scene,refresh
  first=fixes[0]
  other=max(bearing,key=lambda i: min(abs(angle(bearing[i]-bearing[k['view']])) for k in fixes))
  span=min(abs(angle(bearing[other]-bearing[k['view']])) for k in fixes)
  if span>1.3:
   prior=dict(eye=list(np.median([k['eye'] for k in fixes],axis=0)),heading=angle(first['yaw']+bearing[other]),pitch=info['pitch'],focalAt640=201)
   mesh=new_scene(prior['eye'])
   view=decode_world_frame(raw[other],detailed=True,max_width=640)
   from refresh import normalize
   log={};result=refresh(mesh,view,prior,log,methods=(normalize,))
   out.update(crossView=other,crossSpan=math.degrees(span),crossFit=log)
   if result:
    pose=result[0]
    separated=True
    agree=all(math.dist(pose['eye'],k['eye'])<1. and abs(angle(pose['heading']-bearing[other]-k['yaw']))<.06 for k in fixes)
    fixes.append(dict(view=other,eye=pose['eye'],yaw=angle(pose['heading']-bearing[other]),points=pose['supports'],method='render'))
   else:agree=False
 out.update(seconds=time.perf_counter()-t,fixes=fixes,accepted=agree and separated)
 return out
def run():
 meta=read(REF/'eleven-cells/index.json')
 m=SourceBlockLocator(REF/'eleven-cells',meta['revision'],201.)
 print('cameras',m.cameras.shape,flush=True)
 out={}
 with tempfile.TemporaryDirectory(dir=TEMP,prefix='ring-',ignore_cleanup_errors=True) as temp, sync_playwright() as pw:
  ctx=browse(pw,temp)
  try:
   for flag in [True]:
    page=ctx.new_page()
    for mode,raw,truth in views(page,flag,['day','fog']):
     cv2.setRNGSeed(7)
     row=test(m,raw)
     row['nearestInIndex']=float(np.min(np.linalg.norm(m.cameras-truth['pos'],axis=1)))
     row['firstCandidateM']=math.dist(row['top'][0],truth['pos'])
     row['nearestOfSixM']=min(math.dist(p,truth['pos']) for p in row['top'])
     if row['accepted']:
      row['errorM']=math.dist(np.median([p['eye'] for p in row['fixes']],axis=0),truth['pos'])
      row['errorDeg']=abs(math.degrees(angle(row['fixes'][0]['yaw']-truth['yaw'])))
     out[mode+('-fixed' if flag else '-raw')]=row
     write(ROOT/'ring-cross.json',out)
     print(mode,flag,len(row['fixes']),{k:round(row[k],3) for k in ('seconds','nearestInIndex','firstCandidateM','nearestOfSixM','errorM','errorDeg') if k in row},flush=True)
    page.close()
  finally:ctx.close()
if __name__=='__main__':run()
