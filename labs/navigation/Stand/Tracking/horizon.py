"""Filter a sparse height grid for display. Only adjust unsupported spikes on the tested park tile."""
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent))
from paths_mobile import *
import numpy as np
def create():
 route=read(NET/'journey/route.json'); meta=route['terrain']; b=meta['bounds']
 with np.load(NET/'atlas/ariane-world-heightfield.npz') as src: h=src['height'].copy()
 grid=np.fromfile(NET/'journey/horizon.bin','<i2').reshape(meta['rows'],meta['cols'])
 step=meta['stride'];q=h[::step,::step]
 assert np.array_equal(grid,np.where(np.isfinite(q),np.clip(q*8,-32767,32767),-32768).astype('<i2'))
 corrected=grid.copy();changed=[]
 for row,col in np.argwhere(grid!=-32768):
  i,j=row*step,col*step
  x=b['left']+(j+.5)*(b['right']-b['left'])/meta['nx']
  y=b['top']-(i+.5)*(b['top']-b['bottom'])/meta['ny']
  if not (-420<=x<=-160 and 805<=y<=950):continue
  # Small plateaus many metres above all sides of otherwise flat ground.
  region=h[i-5:i+6,j-5:j+6]; z=h[i,j]
  valid=region[np.isfinite(region)]
  if len(valid)<95:continue
  floor=np.median(valid)
  if z-floor<9 or np.mean(abs(valid-floor)<2.5)<.55:continue
  corrected[row,col]=round(8*float(floor))
  changed.append(dict(row=int(row),col=int(col),x=round(float(x),3),y=round(float(y),3),raw=float(z),ground=float(floor)))
 write(ROOT/'height-test.json',dict(revision=route['revision'],stride=step,source=digest(NET/'journey/horizon.bin'),changed=changed))
 (ROOT/'horizon-ground.bin').write_bytes(corrected.tobytes())
 print('changed',len(changed),[(a['x'],a['y'],round(a['raw'],1)) for a in changed])
if __name__=='__main__':create()
