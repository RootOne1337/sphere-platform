"""One closed-loop run, throwaway services and empty session directory per experiment."""
from stand_v3 import *
from probe import browse,scene,sync_playwright
from collections import Counter
import math,subprocess,tempfile,urllib.request
RES=HOME/'results'
class Cycle(Adapter):
 def proxy(self,base,path,data=None):
  if base==old.VISION and path=='/start':
   payload=json.loads(data)
   assert payload['mode']=='walk'
   payload['stops']=stops[1:]
   data=json.dumps(payload).encode()
  return super().proxy(base,path,data)
 def do_GET(self):
  if self.permitted() and self.path=='/scenarios.json':
   return self.send([dict(id='cycle',name='Контрольный маршрут',goal=stops[-1],cases=[dict(id='walk',start=stops[0],heading=1.27,pitch=-.04)])])
  return super().do_GET()
def main(area,weather,seconds):
 global stops
 test=next(row for row in read(RES/'summary-routes.json')['rows'] if row['sector']==area and row['kind']=='random' and row['status']=='complete')
 stops=test['stops']
 loop='--loop' in sys.argv
 if loop:
  from routes import check
  assert not test['returned']
  stops=stops+[stops[0]]
  test=check(stops)
  assert test['status']=='complete'
 old.PORT=8939 if loop else 8938
 old.ORIGIN=f'http://127.0.0.1:{old.PORT}'
 old.VISION_ORIGIN='http://127.0.0.1:8937'
 old.VISION='http://127.0.0.1:8838' if loop else 'http://127.0.0.1:8837'
 with tempfile.TemporaryDirectory(dir=TEMP,prefix='cycle-',ignore_cleanup_errors=True) as temp,LabServer(('127.0.0.1',old.PORT),Cycle) as http:
  old.RESULTS=Path(temp)/'runs';old.RESULTS.mkdir()
  task=subprocess.Popen([sys.executable,'-B',str(BASE/'vision.py'),'--isolated',temp]+(['--loop'] if loop else []),cwd=HOME,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  threading.Thread(target=http.serve_forever,daemon=True).start()
  try:
   for _ in range(100):
    if task.poll() is not None:raise RuntimeError('Observer startup failed')
    try:
     with urllib.request.urlopen(old.ORIGIN+'/nav/world',timeout=3) as resp:
      if json.load(resp).get('walkAutopilot'):break
    except OSError:pass
    time.sleep(.65)
   else:raise RuntimeError('Observer timeout')
   with sync_playwright() as pw:
    ctx=browse(pw,str(Path(temp)/'browser'))
    try:
     pg=ctx.new_page();scene(pg,old.ORIGIN+'/?detail=960')
     pg.locator('#area').select_option('cycle');pg.locator('#weather').select_option(weather)
     pg.locator('#seconds').fill(str(seconds));pg.locator('#start').click()
     pg.wait_for_function('window.standResult',timeout=(seconds+100)*1000)
     s=pg.evaluate('window.standResult')
     if not s.get('id'):raise ValueError(s.get('detail','setup_error')[:120])
     r=read(old.RESULTS/(s['id']+'.json'));events=r['events']
     poses=[e for e in events if e.get('error') is not None]
     res={k:s.get(k) for k in ('result','distance','firstExactSec','firstMovementSec','goalErrorM','turns','blocked')}
     res.update(area=area,weather=weather,total=len(events),positions=len(poses),worst=max([x['error'][0] for x in poses],default=None),planned=test['m'],stops=stops,counts=Counter(e['reason'] for e in events),sources=Counter(e.get('source') or '-' for e in events))
     print(res,flush=True)
     res['trace']=[{k:e.get(k) for k in ('t','truth','pose','error','reason','traveledM')} for e in events if e.get('pose')]
     suffix='-loop' if loop else ''
     if (RES/f'summary-cycle-{area}-{weather}{suffix}.json').exists():suffix+=f'-{int(seconds)}s'
     if (RES/f'summary-cycle-{area}-{weather}{suffix}.json').exists():raise RuntimeError('Existing run ID')
     write(RES/f'summary-cycle-{area}-{weather}{suffix}.json',res)
    finally:ctx.close()
  finally:
   http.shutdown()
   if task.poll() is None:task.terminate()
   task.wait(timeout=12)
if __name__=='__main__':main(*sys.argv[1:3],int(sys.argv[3]))
