from paths_mobile import *
from urllib.request import Request,urlopen
import math,random
origin='http://127.0.0.1:8937'
revision=read(NET/'journey/route.json')['revision']
def api(path,**values):
 r=Request('http://127.0.0.1:8836/'+path,data=json.dumps(dict(revision=revision,mode='walk',**values)).encode(),headers={'Origin':origin,'Content-Type':'application/json'})
 return json.load(urlopen(r,timeout=70))
def scenarios():return json.load(urlopen(origin+'/scenarios.json',timeout=5))

from sector_index import sites,CENTERS
from urllib.parse import urlencode
def make_nodes(points):
 valid=[]
 for eye in points:
  x,y,h=map(float,eye)
  params=urlencode(dict(mode='walk',surface='pavement',x=x,y=y))
  levels=json.load(urlopen(origin+'/api/levels?'+params,timeout=5))['levels']
  for z in levels:
   if abs(h-z-1.55)<.45:
    valid.append([x,y,z]);break
 return valid
def turns(path):
 bearings=[math.atan2(b[1]-a[1],b[0]-a[0]) for a,b in zip(path,path[1:]) if math.dist(a,b)>.1]
 return sum(abs(math.remainder(b-a,math.tau))>math.pi/6 for a,b in zip(bearings,bearings[1:]))
def check(stops,surfaces=('crossings',)):
 start=time.perf_counter();trials=[]
 for surface in surfaces:
  try:d=api('itinerary',stops=stops,**({'surface':surface} if surface else {}))
  except OSError as err:
   d=dict(status='error',reason=type(err).__name__+str(getattr(err,'code','')))
  trials.append(dict(surface=surface,reason=d.get('reason'),stop=d.get('stop')))
  if d['status']=='complete':break
 dt=round(time.perf_counter()-start,3)
 result=dict(stops=stops,returned=stops[0]==stops[-1],status=d['status'],trials=trials,seconds=dt)
 if d['status']=='complete':
  legs=d['legs'];assert len(legs)==len(stops)-1
  for i,leg in enumerate(legs):
   assert leg['fromIndex']==i and math.dist(leg['path'][0],stops[i])<=2.5 and math.dist(leg['path'][-1],stops[i+1])<=2.5
  result.update(m=round(d['distance'],2),turns=turns([p for leg in legs for p in leg['path']]),legMeters=[round(l['distance'],2) for l in legs])
 return result
def main():
 seed=796142;rng=random.Random(seed);rows=[];pools={}
 save=HOME/'results/summary-routes.json'
 for area,c in zip(scenarios(),CENTERS,strict=True):
  assert math.dist(area['cases'][0]['start'][:2],c)<95
  a=area['id'];points=sites(c);nodes=make_nodes(points)
  pools[a]=nodes
  test=[z['start'] for z in area['cases']]+[area['goal']]
  entries=[('original',test)]
  if len(nodes)>=6:
   for j in range(3):
    remaining=list(nodes)
    stops=[remaining.pop(rng.randrange(len(remaining)))]
    while len(stops)<5+(j==1):
     remaining.sort(key=lambda p:math.dist(p,stops[-1]))
     stops.append(remaining.pop(rng.randrange(min(2,len(remaining))) if j!=1 else rng.randrange(len(remaining))))
    if j==2:stops.append(stops[0])
    entries.append(('long' if j==1 else 'random',stops))
  for kind,stops in entries:
   row=dict(sector=a,kind=kind,**check(stops,(None,) if kind=='long' else ('crossings',)));rows.append(row)
   print(a,kind,len(nodes),row['status'],row.get('m'),row['trials'][-1].get('reason'),flush=True)
  write(save,dict(revision=revision,seed=seed,rows=rows))
 for a,b in [('r02','k08'),('k04','r04'),('k04','r03'),('r01','r03')]:
  if min(len(pools[a]),len(pools[b]))<3:continue
  stops=rng.sample(pools[a],2)+rng.sample(pools[b],3);stops.append(stops[0])
  row=dict(sector=a+'-'+b,kind='intercity',**check(stops,(None,)));rows.append(row)
  print(a,b,row['status'],row.get('m'),flush=True)
 write(save,dict(revision=revision,seed=seed,rows=rows))
if __name__=='__main__':main()
