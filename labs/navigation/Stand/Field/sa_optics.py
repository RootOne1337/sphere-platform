"""Direct perspective camera checks on the measured cuts of the sweep, with no synthetic seam."""
from Field.sa_vision import gray,native_f,expose
from Field.refine import measure,fit
from Field import *
import cv2

def direct(scene,eye,h,q,sweep,width,count,offset=0):
    frames,angles=sweep.original
    nearest=np.abs((angles[None,:]+(np.arange(count)[:,None]+offset)*math.tau/count+math.pi)%math.tau-math.pi)
    ids=np.unique(nearest.argmin(1))
    height=width*9//16;f=sweep.focal640*width/640 if hasattr(sweep,'focal640')else native_f(width)
    parts=[]
    for j in ids:
        az=h+angles[j]
        im=expose(gray(cv2.resize(frames[j],(width,height),interpolation=cv2.INTER_AREA)))
        rgb,depth,rays=scene.view(eye,az,q,w=width,h=height,focal=f)
        reference=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
        pairs=measure(reference,im,depth,rays,az,q,width,f,int(j))
        if pairs is not None:parts.append(pairs)
    return fit(parts,nearest=2.2)

def optimize(scene,hit,sweep,levels=None):
    if levels is None:
        wide=getattr(sweep,"focal640",457.)<270.
        levels=((176,5,0.),(208,5,.5),(288 if wide else 224,6,0.),(448 if wide else 320,6,.5))
    tic=time.perf_counter()
    origin=np.asarray(hit.eye,dtype=float);eye=origin.copy()
    heading=hit.heading;pitch=sweep.pitch
    checks=[]
    for w,n,offset in levels:
        r=direct(scene,eye,heading,pitch,sweep,w,n,offset)
        checks.append(r)
        if not r:break
        d=np.asarray(r['shift'])
        if np.linalg.norm(d[:3])>1.8 or abs(d[2])>.40 or abs(d[3])>.19 or abs(d[4])>.05:break
        if r['inliers']<30 or r['ratio']<.18 or r['views']<2:break
        eye+=d[:3];heading=angle(heading+d[3]);pitch+=d[4]
    ok=bool(checks[-1]and checks[-1]['accepted']and checks[-1]['views']>=3 and len(checks)==len(levels)
             and np.linalg.norm(eye-origin)<1.9 and np.linalg.norm(checks[-1]['shift'][:3])<.045)
    return dict(eye=eye.tolist(),heading=heading,pitch=pitch,accepted=ok,checks=checks,
                seconds=scale(time.perf_counter()-tic),mode='perspective')
