"""Evaluate the independent wide landmark vocabulary. Only JPEG bytes enter the localizer."""
from map_view import *
from paths_mobile import *
from coverage_capture import OUT,RES
from scripts.pilot.world_map_lab.visual_sweep import observed_views
from refresh import refresh,normalize
sys.path.insert(0,'D:/SphereRouteLabArtifacts/2026-11-27-world-metre-atlas')
import locate_features_v4 as vocab
def index():
 x=vocab.FeatureLocator.__new__(vocab.FeatureLocator)
 x.index=vocab.VisualWords()
 return x
def locate(m,frames,verify=True):
 started=time.perf_counter()
 imgs=[cv2.cvtColor(cv2.imdecode(np.frombuffer(x,'uint8'),1),cv2.COLOR_BGR2RGB) for x in frames]
 rect,info,masks=observed_views(imgs,201.,reconnect=True)
 hypotheses,regions,n=m.retrieve(rect)
 r=dict(coverage=float(np.mean(masks)),views=len(info['sourceIds']),hypotheses=len(hypotheses),lookup=time.perf_counter()-started,head=hypotheses[:2],accepted=False)
 if verify and hypotheses:
  top=hypotheses[0]
  prior=np.array(top['eye'])
  sector=new_scene(prior)
  fixes=[]
  for i in np.argsort(-np.array(top['inliers'])):
   g=cv2.cvtColor(rect[i],cv2.COLOR_RGB2GRAY)
   if g.shape!=(360,640):g=cv2.resize(g,(640,360),interpolation=cv2.INTER_AREA)
   angle=math.pi/2*int(i)
   seed=dict(eye=prior,heading=top['heading']+angle,pitch=top['pitch'],focalAt640=201)
   d={};hit=refresh(sector,g,seed,d)
   if hit is None:continue
   p=hit[0]
   fixes.append(dict(eye=p['eye'],heading=math.remainder(p['heading']-angle,math.tau),points=p['supports'],view=int(i)))
   if len(fixes)==2:break
  r['fixes']=fixes
  if len(fixes)>=2 and math.dist(fixes[0]['eye'],fixes[1]['eye'])<.7 and abs(math.remainder(fixes[0]['heading']-fixes[1]['heading'],math.tau))<.035:
   r.update(accepted=True,eye=np.mean([p['eye'] for p in fixes],axis=0).tolist(),heading=fixes[0]['heading'])
 r['seconds']=time.perf_counter()-started
 return r
def run():
 started=time.perf_counter();m=index()
 summary=dict(init=time.perf_counter()-started,rows=[])
 target=RES/'summary-global.json'
 if target.exists():summary=read(target)
 for j in sorted(read(RES/'capture-plan.json'),key=lambda a:(a['mode'],a['area'])):
  k=j['id'];d=OUT/k
  if any(r['id']==k for r in summary['rows']) or not (d/'truth.json').exists():continue
  cv2.setRNGSeed(1123)
  frames=[(d/f'{n}.jpg').read_bytes() for n in range(8)]
  try:r=locate(m,frames)
  except ValueError as ex:r=dict(reason=str(ex)[:100],accepted=False)
  tr=read(d/'truth.json')
  r['id']=k
  if r.get('head'):r['candidateError']=math.dist(r['head'][0]['eye'],tr['pos'])
  if r['accepted']:
   r['error']=math.dist(r['eye'],tr['pos']);r['angle']=abs(math.degrees(math.remainder(tr['yaw']-r['heading'],math.tau)))
   r['correct']=r['error']<=2 and r['angle']<=5
  summary['rows'].append(r);write(target,summary)
  print(k,round(r.get('seconds',0),2),r.get('hypotheses'),r.get('candidateError'),r.get('error'),r.get('angle'),flush=True)
if __name__=='__main__':run()
