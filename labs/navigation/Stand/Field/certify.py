"""Close an interrupted scoring stage by comparing the two independent JSON encodings on disk.
No search or camera API is called. The original source and measurements must still be intact.
"""
from Field import *
from Field.validation import grade_all
from Field.scorecard import SETS,report
from datetime import datetime,timezone
import re

def certify(tag,version):
    if not version.isalnum()or tag!='far':raise ValueError('Unexpected trial')
    if (RESULTS/f'summary-first-{version}-{tag}.json').exists():raise FileExistsError('Closed trial')
    pinned=RESULTS/f'summary-seal-{version}-{tag}.json'
    path=RUNS/f'{version}-{tag}.json';spool=path.with_suffix('.ndjson')
    proof=digest(pinned);manifest=read(pinned)['seal']
    if manifest['version']!=version or manifest['experiment']!=tag or manifest['map']!=REV:raise ValueError('Trial identity mismatch')
    if any(digest(SOURCE/name)!=sha for name,sha in manifest['source'].items()):raise ValueError('Unsealed source')
    if any(digest(CACHE/name)!=sha for name,sha in manifest['mapFiles'].items()):raise ValueError('Unsealed map')
    if digest(RUNS/tag/'inputs.json')!=manifest['inputs']or digest(RUNS/tag/'plan.json')!=manifest['plan']:raise ValueError('Input changed')
    keys=read(RUNS/tag/'inputs.json')
    records=[json.loads(line)for line in spool.read_bytes().splitlines()]
    if not all(row.pop('proof')==proof for row in records):raise ValueError('Log identity mismatch')
    if records!=read(path)or len(records)!=SETS[tag]:raise ValueError('Record comparison failed')
    if [q['id']for q in records]!=[r['id']for r in keys]:raise ValueError('Order discrepancy')
    trace=(HOME/'temp'/'field-blind-first.log').read_text('utf-8')
    matched=re.search(r'fixed '+proof+r' count (\d+) resume 0 startup ([0-9.]+)',trace)
    end=re.search(r'processed (\d+) of (\d+) ([0-9.]+) s',trace[trace.rfind('processed '):])
    if not matched or not end or int(end.group(1))!=len(keys):raise ValueError('Timing mismatch')
    scores=grade_all(tag,records)
    write(path.with_name(path.stem+'-scores.json'),scores)
    summary=report(version,[tag])
    proof_summary=dict(version=version,tag=tag,map=REV,proof=proof,result=digest(path),
         spool=digest(spool),secondsToLoad=float(matched.group(2)),secondsWithInputAndIO=float(end.group(3)),
         grade=summary['cases'][tag],utc=datetime.now(timezone.utc).isoformat(),
         closure='Original summary compared native Python objects with JSON values. Verified all JSON decisions and the append-only recording exactly, then scored without further inference.',
         sourceRef='ac02dc2',rows=len(records))
    save(f'first-{version}-{tag}',proof_summary)
    print('certified',proof_summary['result'])
if __name__=='__main__':certify('far','g7')
