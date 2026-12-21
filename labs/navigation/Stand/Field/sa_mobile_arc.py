"""Calibrate overlapping Android images without a location catalogue.

The archive adapter uses only timestamps and ORB-derived camera motion to identify arcs.
Window choice is retrospective unless 'opening' is set. Elapsed time in such cases begins
at the first selected view. The camera may rotate, but should remain in one place.
"""
from Field import *
from Field.archive import captures
from Field.source_sweep import extract
from Field.bundle import adjust
from Field.sa_sweep import LiveSweep
from Field.rings import polar
import cv2
from itertools import groupby

def window(index,duration=5.8,opening=False,limit=10):
    data=read(RUNS/f'archive-{index:02d}.json')
    frames=data['selectedFrames']
    best=None
    for _,seq in groupby(frames,key=lambda a:a['chain']):
        group=list(seq)
        if len(group)<4:continue
        dates=np.array([v['t']for v in group])
        yaw=np.array([v['yaw']for v in group])
        for i in range(len(group)-3):
            end=duration if opening else dates[i]+duration
            j=int(np.searchsorted(dates,end,'right'))
            if j-i<4:continue
            si=i+int(np.argmin(yaw[i:j]));sf=i+int(np.argmax(yaw[i:j]))
            first,last=sorted((si,sf))
            extent=abs(yaw[first]-yaw[last])
            if extent<53. or last-first<3:continue
            # One frame nearest to each target bearing. A stationary image cannot be reused.
            ids=sorted({first+int(np.argmin(abs(yaw[first:last+1]-x)))
                   for x in np.linspace(yaw[first],yaw[last],min(limit,1+round(extent/15.)))})
            if len(ids)<4:continue
            shift=abs(np.diff(yaw[ids]))
            if max(shift)>65:continue
            score=extent-(sum(shift)-extent)-.5*shift.std()-.33*(dates[last]-dates[first])
            if best is None or score>best[0]:best=(score,[group[k]for k in ids])
    if not best:return
    return best[1]

def load(index,rows):
    data=read(RUNS/f'archive-{index:02d}.json')
    src=captures()[index]
    if digest(src)!=data['sha256']:raise ValueError('Different source')
    samples=extract(src,{v['i']:v['t']for v in rows})
    images=[samples[r['i']]for r in rows]
    coarse=np.radians(np.array([r['yaw']for r in rows])-rows[0]['yaw'])
    return images,coarse,dict(sha256=data['sha256'],times=[v['t']for v in rows],
         frames=[v['i']for v in rows],span=scale(rows[-1]['t']-rows[0]['t']))

def calibrate(images,coarse,fast=True):
    started=time.perf_counter()
    if not 4<=len(images)<=18 or len(images)!=len(coarse):raise ValueError('Expected 4 to 18 observations')
    if any(im.shape!=(360,640,3)for im in images):raise ValueError('Lens calibration requires 640 by 360')
    if fast:
        from Field.sa_arc_fit import estimate
        a,b,f,cal=estimate(images,np.asarray(coarse))
    else:
        corrected=[cv2.warpAffine(im,np.float32([[1,0,-.1],[0,1,9.]]),(640,360),
                      flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)for im in images]
        a,b,f,cal=adjust(corrected,np.asarray(coarse),gap_limit=311)
    # Opposite sides of a single panorama must agree after lens alignment.
    if not 186.<f<226. or np.ptp(b)>.19:raise ValueError('Unsupported Android optics')
    aim=float(np.median(b))
    yy,xx=np.mgrid[0:360,0:640]
    x=(xx-319.5)/f;y=(yy-179.5)/f
    views=[]
    for j in range(len(images)):
        dp=aim-b[j]
        z=math.cos(dp)+y*math.sin(dp)
        u=319.6+f*x/z
        v=170.5+f*(y*math.cos(dp)-math.sin(dp))/z
        views.append(cv2.remap(images[j],u.astype('f'),v.astype('f'),cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE))
    sweep=LiveSweep(views,a)
    sweep.original=views,a
    sweep.pitch=aim
    sweep.focal640=f
    cal.update(seconds=scale(time.perf_counter()-started),coverage=scale(360.-cal['maxGapDeg']))
    return sweep,cal

def arcs(duration=5.8,opening=False):
    for i in range(len(captures())):
        rows=window(i,duration,opening)
        if rows is None:continue
        images,initial,p=load(i,rows)
        try:sw,cal=calibrate(images,initial)
        except ValueError as ex:
            print(i,scale(p['span']),len(images),str(ex),flush=True);continue
        print(i,scale(p['span']),len(images),cal['coverage'],cal['focal'],scale(math.degrees(sw.pitch)),cal['p50px'],cal['seconds'],flush=True)
if __name__=='__main__':arcs()
