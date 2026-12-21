from pathlib import Path
import json,os,sys,hashlib,time
BASE=Path(__file__).resolve().parent
HOME=BASE.parent
if HOME.resolve()!=Path('H:/Sphere-Navigation') or HOME.drive.upper()!='H:':raise RuntimeError('The lab requires H:')
LAB=Path('I:/SphereRouteLab/sphere-world-map-routing-20261116')
RESULTS=LAB.parent/'results'
for k in ('TEMP','TMP','TMPDIR'):os.environ[k]=str(HOME/'temp')
for k in ('HOME','USERPROFILE'):os.environ[k]=str(HOME)
for k in ('LOCALAPPDATA','APPDATA','XDG_CACHE_HOME'):os.environ[k]=str(HOME/'cache')
os.environ.update(PLAYWRIGHT_BROWSERS_PATH=str(HOME/'cache/browser'),PYTHONDONTWRITEBYTECODE='1',TORCH_HOME=str(HOME/'cache/torch'),NUMBA_CACHE_DIR=str(HOME/'cache/numba'))
sys.dont_write_bytecode=True
STAND=Path('H:/SphereRouteLabArtifacts/offline-navigation-stand-20261130')
CLIENT=STAND.parent/'black-russia-local11-20261130'
MOBILE=CLIENT/'mobile-world-16.116.0'
NET=Path('I:/SphereRouteLab/black-russia-ariane-scooter4-audit-20261116/world-navigation-20261116/network-detail-20261120')
RUN=Path('D:/SphereRouteLabArtifacts/2026-11-23-ariane')
REF=Path('J:/SphereRouteLab/2026-11-29-urban-reference')
TEMP=HOME/'cache'
TEMP.mkdir(parents=True,exist_ok=True)
def read(p):return json.loads(p.read_bytes())
def write(p,x):
 t=p.with_suffix('.tmp')
 t.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')
 t.replace(p)
def digest(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
