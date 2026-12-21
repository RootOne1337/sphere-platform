from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent))
from serve_mobile import *
old.PORT=8937
old.ORIGIN=old.VISION_ORIGIN='http://127.0.0.1:8937'
old.VISION='http://127.0.0.1:8836'
old.RESULTS=TEMP/'observe-runs';old.RESULTS.mkdir(exist_ok=True)
report=read(ROOT/'height-test.json')
if digest(files['/journey/horizon.bin'])!=report['source'] or report['revision']!=revision:raise RuntimeError('Different horizon')
files['/journey/horizon.bin']=ROOT/'horizon-ground.bin'
if __name__=='__main__':
 with LabServer(('127.0.0.1',8937),Adapter) as http:
  print('Local navigation 0.3.0 on http://127.0.0.1:8937/',flush=True)
  http.serve_forever()
