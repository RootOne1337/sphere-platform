"""Run a new bounded series. Never write into a previous results directory."""
from paths_mobile import *
import datetime,shutil,subprocess,re
from start_lab import check
import seal
def prepare():
 if not all(check(k) for k in ('planner','stand','vision')):raise RuntimeError('Start the local lab first')
 if not (TEMP/'coverage-index/index.json').is_file():raise RuntimeError('Build sector_index.py first')
 if shutil.disk_usage(HOME).free<17*2**30:raise RuntimeError('Free space guard')
 parent=HOME/'results/batches'
 if parent.exists() and (parent.is_junction() or parent.is_symlink() or parent.resolve()!=parent):raise RuntimeError('Unexpected root')
 if parent.exists() and sum(p.stat().st_size for p in parent.rglob('*') if p.is_file())>2*2**30:raise RuntimeError('Batch review due at 2 GiB')
 return parent
def main():
 parent=prepare()
 if '--check' in sys.argv:
  print('Ready',parent);return
 name=datetime.datetime.now().strftime('NAV-%Y%m%d-%H%M%S')
 dest=parent/name
 dest.mkdir(parents=True,exist_ok=False)
 env={**os.environ,'SPHERE_RUN_ID':name}
 for cmd in ['coverage_capture','coverage_capture --holdout','coverage_run','global_test','benchmark','consensus','alignment','client_replay --sectors']:
  module,*args=cmd.split()
  print(name,cmd,flush=True)
  subprocess.run([sys.executable,'-B','-u',str(BASE/(module+'.py')),*args],cwd=HOME,env=env,check=True)
 seal.MATRIX=dest/'matrix';seal.RES=dest
 seal.seal(True)
 subprocess.run([sys.executable,'-B',str(BASE/'catalog.py'),'--refresh'],cwd=HOME,check=True)
 print('Complete',dest)
if __name__=='__main__':main()
