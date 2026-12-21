"""Only compact verified captures from this specific batch. Other roots are never cleanup candidates."""
from paths_mobile import *
import re
MATRIX=HOME/'temp/matrix'
RES=HOME/'results'
def guard(p,dir):
 if not p.is_relative_to(dir) or p.resolve()!=p.absolute():raise RuntimeError('Invalid path')
 for part in (p,*p.parents):
  if part==HOME:break
  if part.is_junction() or part.is_symlink() or part.stat(follow_symlinks=False).st_file_attributes&1024:raise RuntimeError('Link refused')
  if (part if part.is_dir() else part.parent).joinpath('.hold').exists():raise RuntimeError('Protected batch')
 if not p.is_file() or p.stat().st_nlink!=1:raise RuntimeError('Unexpected file type')
def manifest():
 batches=[read(RES/(k+'-plan.json')) for k in ('capture','control')]
 jobs={j['id']:j for b in batches for j in b}
 assert len(jobs)==80
 keep={'k01-day','k04-fog'}
 evidence={}
 for key in ('cold','global','sectors','consensus'):
  file=RES/f'summary-{key}.json'
  rows=read(file)['rows']
  required=set(jobs) if key in ('sectors','consensus') else {j['id'] for j in batches[0]}
  if {r['id'] for r in rows}!=required or len(rows)!=len(required):raise ValueError('Unfinished '+key)
  keep.update(r['id'] for r in rows if r.get('accepted') and not r.get('correct'))
  evidence[key]=digest(file)
 alignment=RES/'summary-alignment.json'
 verified=read(alignment)['rows']
 if {x['id'] for x in verified}!={x['id'] for x in read(RES/'summary-consensus.json')['rows'] if x['accepted']}:raise ValueError('Unfinished contour audit')
 evidence['alignment']=digest(alignment)
 keep.update(x['id'] for x in verified if x['accepted'] and not x.get('correct'))
 items=[];summary=[];protected=0
 for k,job in jobs.items():
  if not re.fullmatch(r'(h-)?[kr][0-9]{2}-(night|fog|day|mobile-slot)',k):raise ValueError(k)
  d=MATRIX/k;guard(d/'truth.json',MATRIX)
  meta=read(d/'truth.json')
  if not all(meta[x]==v for x,v in job.items()) or len(meta['hashes'])!=8:raise ValueError('Metadata mismatch')
  summary.append(meta)
  for n,h in enumerate(meta['hashes']):
   file=d/(str(n)+'.jpg')
   if not file.exists() and k not in keep and (RES/'summary-evidence.json').exists():
    if any(v['id']==k and v['hashes'][n]==h for v in read(RES/'summary-evidence.json')['captures']):continue
   guard(file,MATRIX)
   if digest(file)!=h:raise RuntimeError('Changed image')
   if k in keep:protected+=file.stat().st_size
   else:items.append((file,h,file.stat().st_size))
 return dict(id='NAV-20261219-002' if RES==HOME/'results' else RES.name,sources=evidence,hold=sorted(keep),heldBytes=protected,captures=summary),items
def seal(apply=False):
 data,items=manifest()
 print('hold',data['hold'],'eligible',len(items),'bytes',sum(i[2] for i in items))
 if not apply or not items:return
 target=RES/'summary-evidence.json'
 if target.exists() and read(target)!=data:raise RuntimeError('Evidence already sealed')
 write(target,data)
 if read(target)!=data:raise RuntimeError('Unverified manifest')
 released=0
 for file,h,n in items:
  guard(file,MATRIX)
  if digest(file)!=h:raise RuntimeError('Changed file')
  file.unlink();released+=n
 write(RES/'summary-release.json',dict(manifest=digest(target),bytes=released,files=len(items),at=time.time()))
if __name__=='__main__':seal(sys.argv[1:]==['--apply'])
