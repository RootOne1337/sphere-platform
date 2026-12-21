"""Audit executed paths independently of the observer's terminal reason."""
from paths_mobile import *
import math,statistics
RES=HOME/'results'
def audit(r):
 trace=r['trace'];waypoints=[];index=0
 for stop in r['stops']:
  event=next((j for j in range(index,len(trace)) if math.dist(trace[j]['truth'][:2],stop[:2])<=1.5),None)
  if event is None:break
  index=event+1
  waypoints.append(round(trace[event]['t'],3))
 finished=r['result']=='arrived' and len(waypoints)==len(r['stops']) and r['distance']>1.5
 r={**r,'largestGap':max((round(y['t']-x['t'],3) for x,y in zip(trace,trace[1:])),default=None)}
 return dict(**{k:r[k] for k in ('area','weather','result','total','positions','planned','distance','firstExactSec','firstMovementSec','goalErrorM','worst','stops','counts','largestGap')},passed=waypoints,finished=finished)
def stats(rows):
 good=[z for z in rows if z.get('correct')]
 timings=sorted(r['seconds'] for r in good)
 return dict(n=len(rows),correct=len(good),false=sum(bool(x['accepted']) and not x.get('correct',False) for x in rows),refused=sum(not x['accepted'] for x in rows),
  within10=sum(t<=10 for t in timings),withCapture=sum(r['seconds']+r.get('capture',0)<=10 for r in good),
  median=round(statistics.median(timings),3) if timings else None,p95=timings[math.ceil(.95*len(timings))-1] if timings else None,
  worst=max((r.get('err',r.get('error')) for r in good),default=None))
def summarize():
 data=dict(id='NAV-20261219-002',date='2026-12-19',version='0.4.0',stage='experimental',methods={})
 for key in ('cold','global','sectors','consensus'):
  rows=read(RES/f'summary-{key}.json')['rows']
  assert len(rows)==(40 if key in ('cold','global') else 80)
  data['methods'][key]=[stats(rows[i:i+40]) for i in range(0,len(rows),40)]
 routes=read(RES/'summary-routes.json')['rows']
 data['planner']={k:dict(n=sum(r['kind']==k for r in routes),valid=sum(r['kind']==k and r['status']=='complete' for r in routes)) for k in sorted({r['kind'] for r in routes})}
 data['cycles']=[audit(read(p)) for p in sorted(RES.glob('summary-cycle-*.json'))]
 for key in ('replay','replay-sectors'):
  rows=read(RES/f'summary-{key}.json')
  assert len(rows)==13 and all('failure' not in r for r in rows)
  data[key]={}
  for kind in ('video','archive'):
   w=[win for r in rows if r['kind']==kind for win in r['windows']]
   data[key][kind]=dict(sources=sum(r['kind']==kind for r in rows),frames=sum(x['frames'] for x in w),windows=len(w),tested=sum(x['frames']>=4 for x in w),consensus=sum(x['accepted'] for x in w))
 if (RES/'summary-fresh.json').exists():
  extra=read(RES/'summary-fresh.json')['rows']
  if len(extra)==10:data['prospective']=stats(extra)
 return data
if __name__=='__main__':
 data=summarize()
 for c in data['cycles']:print(c['area'],c['weather'],c['result'],c['distance'],c['passed'])
 write(RES/'summary-review.json',data)
