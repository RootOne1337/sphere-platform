"""Audit only accepted experimental proposals; never promote an earlier rejection.
Test independent visibility of 3D contours across the full observed horizontal field.
"""
from consensus import *
from map_view import sc
def support(mesh,g,eye,yaw,pitch):
 rgb,z,rays=mesh.view(eye,yaw,pitch)
 ref=normalize(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY))
 camera=normalize(g)
 # Use only strong reference edges with finite scene depth, away from sky and screen borders.
 da=cv2.Canny(ref,110,220)>0;db=cv2.Canny(camera,110,220)>0
 depth=(z>2)&(z<105)
 da&=depth;da[:70]=False;da[-60:]=False;da[:,:100]=False;da[:,-100:]=False
 if da.sum()<200:return None
 dt=cv2.distanceTransform(np.uint8(~db),cv2.DIST_L2,3)
 # Compare the same projected contours to 4 negative controls, shifted in pixel space.
 match=(dt<1.6).astype('f')
 exact=float(match[da].mean())
 chance=float(np.mean([np.roll(match,k,axis=axis)[da].mean() for k in (-19,19) for axis in (0,1)]))
 return round((exact-chance)/max(.05,1-chance),4)
def check(m,raw):
 r=locate(m,raw)
 if not r['accepted']:return r
 imgs=[cv2.cvtColor(cv2.imdecode(np.frombuffer(x,'uint8'),1),cv2.COLOR_BGR2RGB) for x in raw]
 _,info,_=observed_views(imgs,201.,reconnect=True)
 eye=np.median([x['eye'] for x in r['fixes']],axis=0);mesh=new_scene(eye)
 heading=r['fixes'][0]['yaw']
 q=[]
 for k,a in zip(info['sourceIds'],info['relativeDeg']):
  g=decode_world_frame(raw[int(k)],detailed=True,max_width=640)
  v=support(mesh,g,eye,heading+math.radians(a),info['pitch'])
  if v is not None:q.append(v)
 r.update(edge=q,accepted=len(q)>=6 and float(np.median(q))>.12 and sum(v>.08 for v in q)>=5)
 if not r['accepted']:r['reason']='weak_contour_alignment'
 return r
def main():
 m=SourceBlockLocator(INDEX,REV,201.)
 dst=RES/'summary-alignment.json'
 base=read(RES/'summary-consensus.json')['rows']
 assert len(base)==80
 rows=[];jobs=[x['id'] for x in base if x['accepted']]
 for k in jobs:
  d=OUT/k;frames=[(d/f'{n}.jpg').read_bytes() for n in range(8)]
  raw=evaluate(m,frames,check)
  truth=read(d/'truth.json')
  assert truth['hashes']==[hashlib.sha256(b).hexdigest() for b in frames]
  row=score(raw,truth,m);row['edge']=raw.get('edge',[]);rows.append(row)
  print(k,row['reason'],row.get('err'),np.median(row['edge']) if row['edge'] else '-',row['seconds'],flush=True)
  write(dst,dict(base='summary-consensus.json',index=m.signature,requested=len(jobs),rows=rows))
if __name__=='__main__':main()
