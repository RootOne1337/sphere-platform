"""On-demand H: lab, loopback only. No Docker or external client."""
from paths_mobile import *
import subprocess,urllib.request
from contextlib import ExitStack
http=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def request(port,path):
 try:
  with http.open('http://127.0.0.1:'+str(port)+path,timeout=3) as r:
   return json.load(r)
 except (OSError,ValueError):return {}
def check(service):
 if service=='planner':return bool(request(18859,'/api/world'))
 if service=='stand':return request(8937,'/lab-status').get('service')=='sphere-mobile-bench'
 data=request(8937,'/nav/world')
 return data.get('walkAutopilot') and data.get('mapRevision')==read(NET/'journey/route.json')['revision']
def main():
 if sys.executable.lower()!=str(HOME/'runtime/python.exe').lower():raise RuntimeError('Use the H: launcher')
 children=[]
 try:
  for service,script in [('planner','planner.py'),('stand','Tracking/stand_v3.py'),('vision','vision.py')]:
   if check(service):continue
   print('Starting',service,flush=True)
   p=subprocess.Popen([sys.executable,'-B','-u',str(BASE/script)],cwd=HOME)
   children.append(p)
   for i in range(140):
    if any(v.poll() is not None for v in children):raise RuntimeError(service+' failed')
    if check(service):break
    time.sleep(.5)
   else:raise RuntimeError(service+' unavailable')
  print('Ready   http://127.0.0.1:8937/?detail=320',flush=True)
  if '--test' in sys.argv:
   subprocess.run([sys.executable,'-B','-u',str(BASE/'Tracking/trial.py'),'last'],cwd=HOME,check=True)
   print('Test complete. See H:/Sphere-Navigation/Stand/Tracking/last-*.json')
   return
  if children:
   print('Keep this window open. Ctrl+C to stop the local lab.',flush=True)
   while all(p.poll() is None for p in children):time.sleep(2)
   raise RuntimeError('A lab component exited')
 except KeyboardInterrupt:pass
 finally:
  for p in reversed(children):
   if p.poll() is None:p.terminate()
   try:p.wait(4)
   except subprocess.TimeoutExpired:p.kill()
if __name__=='__main__':main()
