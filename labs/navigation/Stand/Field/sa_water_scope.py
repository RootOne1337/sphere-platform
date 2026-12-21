"""Single-factor exterior diagnostic, in memory only. Never write game/config files."""
from Field import *
import hashlib

BASELINE='39674696c10d7a07330d5686ee5011dd7e50c7c3adb44283d2ba67eea6a484b3'
RESOURCE='data/water.dat'
ROW=188

def exterior(source):
    raw=source.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=BASELINE or digest(MOBILE/RESOURCE)!=BASELINE:
        raise ValueError('Surface diagnostic requires the matched 16.116 baseline')
    lines=raw.splitlines(keepends=True)
    corner=np.array(lines[ROW-1].split()[:-1],'d').reshape(-1,7)[:,:3]
    if set(map(tuple,corner))!={(x,y,1499.) for x in (-1772,-2100) for y in (-1436,-1272)}:
        raise ValueError('Unknown elevated surface')
    return b''.join(lines[:ROW-1]+lines[ROW:])

def probe(profile,paths,index):
    """Update the in-memory HTTP response and its declared length together."""
    if profile!='range':raise ValueError('Exterior test only supports range')
    url='/game/'+RESOURCE
    body=exterior(paths[url])
    entries=json.loads(index)
    entry,=(e for e in entries if e['path']==RESOURCE)
    entry.update(size=len(body))
    return {url:body},json.dumps(entries).encode()
