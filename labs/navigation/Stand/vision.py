"""Launch the archived walking stack without changing the working Docker services."""
from paths_mobile import *
import runpy
os.environ.update(OPENBLAS_NUM_THREADS='2',OMP_NUM_THREADS='2',MKL_NUM_THREADS='2',PYTHONDONTWRITEBYTECODE='1')
data=RESULTS/'2026-11-22-live-destination'
dinodir=TEMP/'dinov2-7764ea0f912e53c92e82eb78a2a1631e92725fc8'
config=read(RUN/'live-preflight/working-walk-20261123/walk-material-lens201.json')
for k in ['gallery','index','matcher','folder','materialIndex']:
 config[k]='I:'+config[k][2:]
config.pop('materialIndex',None)
config.update(gpu=sys.executable,source=str(dinodir),weights=str(TEMP/'dinov2_vits14_pretrain.pth'),geometryVerifier='sparse')
if not (dinodir/'dinov2/hub/backbones.py').is_file():raise RuntimeError('Missing model code')
if digest(Path(config['weights']))!='b938bf1bc15cd2ec0feacfe3a1bb553fe8ea9ca46a7e1d8d00217f29aef60cd9':raise RuntimeError('Unexpected DINOv2 model')
if __name__=='__main__':
 if '--check-model' in sys.argv:
  import numpy as np
  from scripts.pilot.world_map_lab.world_scene_retrieval import Encoder
  net=Encoder(Path(config['source']),Path(config['weights']))
  r=net.encode([np.zeros((360,640,3),np.uint8)])
  print('Encoder',net.device,str(type(r)),getattr(r,'shape',None),flush=True)
  sys.exit()
 write(TEMP/'walk-live.json',config)
 args=['live_destination','--atlas',data/'scooter4-world.npz','--logs',TEMP/'tracking-sessions','--planner','http://127.0.0.1:8937','--port','8836','--origin','http://127.0.0.1:8937','--search-hfov','70','--drive-region','Подъезд к рынку','--world-search-config',TEMP/'walk-live.json','--source-block-index',REF/'eleven-cells','--pedestrian-material-overlay',REF/'junction-walkways-v1.bin','--detail-folder',NET,'--terrain-overview',RUN/'overview','--texture-pack',NET,'--water',Path('D:/BLACK_RUSSIA_Ariane/BLACK_RUSSIA_Ariane/data/water.dat')]
 for label,name in [('Южный','district-grid'),('Карта мира','whole-world-sparse'),('Подъезд к рынку','market')]:
  args.extend(['--search-atlas',label,RESULTS/({'district-grid':'2026-11-22-south-market-run/scenery/district-grid.npz','whole-world-sparse':'2026-11-22-south-market-run/whole-world-sparse.npz','market':'2026-11-22-market-acquisition/market.npz'}[name])])
 for label in ['haze','dark-haze','short-dark-haze','dusk-reference','night-reference']:
  args.extend(['--walk-weather-atlas',label,RUN/'weather-walk'/('references-k01-'+label+'.npz')])
 if '--isolated' in sys.argv:
  isolated=Path(sys.argv[sys.argv.index('--isolated')+1]).resolve(strict=True)
  if isolated.parent!=TEMP or not isolated.name.startswith('cycle-'):raise RuntimeError('Test directory outside lab')
  logs=isolated/'empty-sessions'
  logs.mkdir()
  for key,val in [('--source-block-index',TEMP/'coverage-index'),('--port','8838' if '--loop' in sys.argv else '8837'),('--logs',logs)]:
   args[args.index(key)+1]=val
 import track
 track.activate()
 sys.argv=list(map(str,args))
 runpy.run_module('scripts.pilot.world_map_lab.live_destination',run_name='__main__')
