"""Use a sparse proposal, then confirm the entire panorama with distributed render matches."""
from benchmark import *
from ring_cross import observed_views,decode_world_frame
from refresh import new_scene,refresh,normalize
def confirm(raw,info,bear,proposal,gate=None):
 eye=proposal['eye'];yaw=proposal['yaw']
 first=proposal['view'];mesh=new_scene(eye)
 order=sorted(bear,key=lambda i:-abs(angle(bear[i]-bear[first])))
 accepted=[];hits=[]
 for i in order:
  if abs(angle(bear[i]-bear[first]))<1.28:continue
  if any(abs(angle(bear[i]-bear[k['view']]))<1.28 for k in accepted):continue
  prior=dict(eye=eye,heading=angle(yaw+bear[i]),pitch=info['pitch'],focalAt640=201)
  g=decode_world_frame(raw[i],detailed=True,max_width=640)
  diag={};hit=refresh(mesh,g,prior,diag,methods=(normalize,))
  if not hit:continue
  p=hit[0];dyaw=angle(p['heading']-bear[i])
  if p['supports']<60 or math.dist(p['eye'],eye)>.70 or abs(angle(dyaw-yaw))>.035:continue
  hit=dict(view=i,eye=p['eye'],yaw=dyaw,points=p['supports'])
  hits.append(hit)
  if all(math.dist(k['eye'],p['eye'])<.55 and abs(angle(k['yaw']-dyaw))<.035 for k in accepted):accepted.append(hit)
  if len(accepted)>=2 and max(abs(angle(bear[k['view']]-bear[first])) for k in accepted)>2.15:
   hits=[proposal]+accepted
   if gate is not None and not gate(mesh,raw,info,bear,hits):return []
   return hits
 return []
def locate(m,raw,gate=None):
 started=time.perf_counter()
 imgs=[cv2.cvtColor(cv2.imdecode(np.frombuffer(x,'uint8'),1),cv2.COLOR_BGR2RGB) for x in raw]
 _,info,masks=observed_views(imgs,201.,reconnect=True)
 bear={int(k):math.radians(v) for k,v in zip(info['sourceIds'],info['relativeDeg'])}
 reject=dict(accepted=False,fixes=[])
 if info['maxGapDeg']>100 or len(bear)<5:return {**reject,'reason':'partial_sweep'}
 features=[];votes=[];pool=[]
 for i in bear:
  gray=decode_world_frame(raw[i],detailed=True,max_width=960)
  data=[]
  for view in (cv2.resize(gray,(640,360),interpolation=cv2.INTER_AREA),gray):
   keys,desc=m.det.detectAndCompute(view,None)
   if desc is not None:data.append((desc,(np.float32([k.pt for k in keys])+.5)*(640/view.shape[1])-.5))
  if not data:continue
  desc,uv=[np.concatenate(v) for v in zip(*data)]
  hist={};m.rank(desc[::2],hist)
  votes.append(hist['votes']);features.append((i,desc,uv))
 if not votes:return reject
 combined=np.mean(votes,axis=0)
 peak=combined.argmax()
 order=sorted(range(len(features)),key=lambda j:-max(votes[j][m.neighbours[peak]]))
 tried=[];seen=set()
 for j in order:
  if time.perf_counter()-started>8.6:break
  i,desc,uv=features[j];rank=combined+.40*votes[j]
  candidates=[]
  for k in np.argsort(-rank):
   if all(math.dist(m.cameras[k],m.cameras[x])>23 for x in candidates):candidates.append(int(k))
   if len(candidates)==3:break
  hist=dict(votes=combined.copy(),renderSeeds=[]);diag={}
  fit=m.verify(candidates,desc,uv,{},diag,hist)
  if 'ambiguousCopy' in diag:continue
  proposals=([fit] if fit else [])+[p for p in hist['renderSeeds'] if p['supports']>=16]
  for p in proposals:
   yaw=angle(p['heading']-bear[i])
   if any(math.dist(q['eye'],p['eye'])<.35 and abs(angle(q['yaw']-yaw))<.018 for q in tried):continue
   if len(tried)>=3:break
   prior=dict(view=i,eye=p['eye'],yaw=yaw,points=p['supports'])
   tried.append(prior)
   hits=confirm(raw,info,bear,prior,gate)
   if hits:return dict(accepted=True,fixes=hits)
 return {**reject,'reason':'render_disagrees' if tried else 'no_unambiguous_seed'}
def run():
 m=SourceBlockLocator(INDEX,REV,201.)
 dst=RES/'summary-consensus.json'
 rows=read(dst)['rows'] if dst.exists() else []
 for j in read(RES/'capture-plan.json')+read(RES/'control-plan.json'):
  k=j['id']
  if any(x['id']==k for x in rows):continue
  d=OUT/k;frames=[(d/f'{n}.jpg').read_bytes() for n in range(8)]
  raw=evaluate(m,frames,locate);truth=read(d/'truth.json')
  assert truth['hashes']==[hashlib.sha256(b).hexdigest() for b in frames]
  row=score(raw,truth,m);rows.append(row)
  print(k,row['reason'],row.get('err'),row.get('angle'),row['seconds'],flush=True)
  write(dst,dict(index=m.signature,rows=rows))
if __name__=='__main__':run()
