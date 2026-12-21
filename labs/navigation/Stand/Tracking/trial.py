"""Evaluate motion in the local simulator. Only the evaluation reads ground truth."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from probe import *

from collections import Counter
import math
def analyze(r):
 e=r['events'];v=[x for x in e if x.get('error') is not None]
 return dict(positions=len(v),lastFixSec=v[-1]['t'] if v else None,maxErrorM=max([x['error'][0] for x in v],default=None),elapsed=e[-1]['t'] if e else 0,dropped=r['summary'].get('rtp',{}).get('packetsLost'))
def trial(page,mode,seconds,goal,label,service,ground,seed=0):
 errors=[];paths=Counter()
 page.on('pageerror',lambda e: errors.append(str(e)[:200]))
 def record(r):
  if '/nav/' in r.url:paths[r.url.split('/nav/')[1].split('?')[0]+' '+str(r.status)]+=1
 page.on('response',record)
 if not ground:page.route('**/journey/horizon.bin*',lambda r:r.fulfill(status=200,content_type='application/octet-stream',body=(NET/'journey/horizon.bin').read_bytes()))
 scene(page,f'http://127.0.0.1:{service}/?detail=320')
 page.locator('#seed').fill(str(seed))
 page.locator('#weather').select_option(mode)
 if goal:page.locator('#goal').fill(goal)
 page.locator('#seconds').fill(str(seconds))
 page.locator('#start').click()
 page.wait_for_function('window.standResult',timeout=(seconds+88)*1000)
 s=page.evaluate('window.standResult')
 if not s.get('id'):raise RuntimeError(str(s)[:220])
 folder='observe-runs'
 r=read(TEMP/folder/(s['id']+'.json'))
 ev=r['events']
 data=analyze(r)
 data.update({k:s.get(k) for k in ('date','id','scenario','result','detail','distance','goalErrorM','firstExactSec','firstMovementSec','frames','turns','blocked','mapRevision','navigationAttempt')})
 data.update(events=Counter(x['reason'] for x in ev),sources=Counter(x.get('source') or '-' for x in ev),errors=errors,requests=paths,overlay=ground,port=service)
 print(label,str({k:data.get(k) for k in ('result','firstExactSec','distance','goalErrorM','positions','frames','maxErrorM','blocked','sources','errors','detail')}),flush=True)
 write(ROOT/(label+'.json'),data)
 write(ROOT/(label+'-events.json'),[dict((k,x.get(k)) for k in ('t','frame','reason','source','error','supports','latency','truth','pose','traveledM','remaining')) for x in ev])
 return data
def run():
 import argparse
 p=argparse.ArgumentParser()
 p.add_argument('label');p.add_argument('--port',type=int,default=8937,choices=[8937])
 p.add_argument('--seconds',type=int,default=25);p.add_argument('--original',action='store_true')
 p.add_argument('--goal',default='-169.9 639.0 11.25');p.add_argument('--seed',type=int,default=0)
 p.add_argument('--modes',nargs='+',default=['day','night','fog','mobile-slot'])
 args=p.parse_args()
 with tempfile.TemporaryDirectory(dir=TEMP,prefix='trial-',ignore_cleanup_errors=True) as temp, sync_playwright() as pw:
  ctx=browse(pw,temp)
  try:
   for m in args.modes:
    page=ctx.new_page()
    try:trial(page,m,args.seconds,args.goal,args.label+'-'+m,args.port,not args.original,args.seed)
    finally:page.close()
  finally:ctx.close()
if __name__=='__main__':run()
