"""Local compatibility launcher for the preserved Sphere lab. Never starts the game."""
from paths_mobile import *
import importlib.util
import threading
from urllib.parse import urlsplit, parse_qs
from http.server import ThreadingHTTPServer
import re,sqlite3
sys.dont_write_bytecode=True
CODE=LAB/'scripts/pilot/world_map_lab'
DATA=NET
def use(name,p):
 spec=importlib.util.spec_from_file_location(name,p)
 mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
os.environ['SPHERE_BENCH_PORT']='8937'
old=use('offline_stand', STAND/'stand.py')
detail=use('detail_scene',CODE/'detail_scene_service.py')
old.VISION='http://127.0.0.1:8836'
old.VISION_ORIGIN='http://127.0.0.1:8937'
old.MAP='http://127.0.0.1:18859'
old.MAP_READ.update({'/world.png','/drive.png','/walk.png'})
old.LAB=Path('I:/SphereRouteLab')
old.NETWORK=NET
old.REFERENCE=REF
old.RESULTS=TEMP/'observe-runs'
old.RESULTS.mkdir(exist_ok=True)
old.MOBILE=MOBILE
old.ARIANE_RUN=RUN
vendor=NET/'viewer-deps/node_modules/three'
if read(vendor/'package.json')['version']!='0.180.0':raise RuntimeError('Three version mismatch')
revision=read(NET/'journey/route.json')['revision']
with sqlite3.connect((DATA/'detail-scene.sqlite').as_uri()+'?mode=ro&immutable=1',uri=True) as db:
 if json.loads(db.execute('select value from meta').fetchone()[0])['revision']!=revision:raise RuntimeError('Scene token mismatch')
files={'/journey/'+name:NET/'journey'/name for name in ('route.json','premier.glb','faggio.glb','vehicles.json','horizon.bin','terrain.jpg')}
for name in ('scene','path','vehicle'):
 files['/journey/'+name+'.mjs']=CODE/('journey_'+name+'.mjs')
for name,rel in detail.VENDOR.items():
 files[('/detail/utils/' if name=='BufferGeometryUtils.js' else '/detail/js/')+name]=vendor/rel
files['/detail/js/terrain-materials.mjs']=CODE/'ariane_terrain_materials.mjs'
for p in files.values():
 if not p.is_file():raise FileNotFoundError(p)
mime={'.js':'text/javascript','.mjs':'text/javascript','.json':'application/json','.jpg':'image/jpeg','.glb':'model/gltf-binary','.bin':'application/octet-stream'}
writes=threading.Lock()
def trim():
 runs=sorted([p for p in old.RESULTS.glob('*.json') if old.ID.fullmatch(p.stem) and p.is_file() and not p.is_symlink()],key=lambda p:p.stat().st_mtime,reverse=True)
 for p in runs[6:]:
  if p.resolve().parent==old.RESULTS.resolve():p.unlink()
class Adapter(old.Handler):
 def end_headers(self):
  self.send_header('X-Content-Type-Options','nosniff')
  self.send_header('Cross-Origin-Resource-Policy','same-origin')
  self.send_header('X-Frame-Options','DENY')
  super().end_headers()
 def do_GET(self):
  if not self.permitted():return self.send({},403)
  q=urlsplit(self.path);path=q.path
  if path=='/lab-status':return self.send(dict(service='sphere-mobile-bench',mapRevision=revision,client='16.116.0',keptRuns=6))
  if path in files:
   p=files[path];return self.send(p.read_bytes(),typ=mime[p.suffix])
  if path.startswith('/detail/') or path=='/api/neighborhood':
   try:r=detail.read_scene(DATA,path,parse_qs(q.query,max_num_fields=16))
   except (ValueError,TypeError,KeyError,IndexError):return self.send({},400)
   if not r:return self.send({},404)
   code,data,typ,enc=r
   self.send_response(code)
   self.send_header('Content-Type',typ);self.send_header('Content-Length',str(len(data)))
   self.send_header('Cache-Control','private, max-age=900')
   if enc:self.send_header('Content-Encoding',enc)
   self.end_headers();self.wfile.write(data);return
  if path.startswith('/journey/'):return self.send({},404)
  return super().do_GET()
 def do_POST(self):
  if urlsplit(self.path).path=='/results':
   with writes:
    super().do_POST()
    if self.permitted() and self.headers.get('Origin')==old.ORIGIN:trim()
    return
  super().do_POST()
class LabServer(ThreadingHTTPServer):
 request_queue_size=64
 def handle_error(self,request,address):
  if not isinstance(sys.exc_info()[1],(BrokenPipeError,ConnectionResetError,ConnectionAbortedError)):super().handle_error(request,address)
if __name__=='__main__':
 with LabServer(('127.0.0.1',8937),Adapter) as http:
  print('Sphere offline lab is ready on 127.0.0.1:8937',flush=True)
  http.serve_forever()
