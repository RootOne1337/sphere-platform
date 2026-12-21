"""Regression on the exact marked bush, same pose in each pair. The colour test is daylight-specific."""
from Field.sa_profile import *
from Field.sa_session import run
from Field.sa_trial import Observer
import cv2
SAMPLES=[('original',12,1),('base',12,1),('base',8,9),('base',22,8)]
ROI=[1454,494,1579,580]
def generate(mode,h,w,fixed):
    prefix=f'{h}-{w}-'+('fix'if fixed else 'base')if mode=='base'else ('alpha' if fixed else 'initial')
    path=NATIVE/f'leaf-{prefix}.png'
    meta=path.with_suffix('.json')
    options=preset(fixed)[0] if mode=='base'else leaf_order()[0]if fixed else {}
    obs=Observer()
    with run('range',observe=obs,overlay={**leaf_fixture(h,w),**options})as page:
        page.wait_for_timeout(2400)
        page.locator('#screen').screenshot(path=str(path))
        write(meta,dict(eye=obs.eye[-1][2:],body=obs.body[-1][2:],flags=5 if fixed else None))
    return path,read(meta)

def measure(im):
    x,y,end,bottom=ROI
    b,g,r=cv2.split(im[y:bottom,x:end].astype('i2'))
    cyan=(g-r>15)&(b-r>30)&(b>70)
    return dict(cyan=int(cyan.sum()),p90BlueMinusRed=scale(np.percentile(b-r,90)),
                meanBGR=[scale(v.mean())for v in (b,g,r)])
def compare():
    pairs=[]
    for mode,h,w in SAMPLES:
        a,pose=generate(mode,h,w,False)
        b,check=generate(mode,h,w,True)
        if pose['eye']!=check['eye']or pose['body']!=check['body']:raise ValueError('Different poses')
        old,new=cv2.imread(str(a)),cv2.imread(str(b))
        if old.shape!=(1080,1920,3)or old.shape!=new.shape:raise ValueError('Unexpected dimensions')
        i,j=measure(old),measure(new)
        if mode=='original':
            if i['cyan']<3000 or j['cyan']>i['cyan']*.25:raise ValueError('Original blue edge has returned')
            for f,name in [(a,'before'),(b,'after')]:
                shutil.copyfile(f,HOME/'reports'/f'sa-leaf-{name}.png')
        pairs.append(dict(mode=mode,hour=h,weather=w,pose=pose['eye'],before=i,after=j,
                          sha=[digest(a),digest(b)]))
        print(mode,h,w,i['cyan'],j['cyan'],flush=True)
    save('sa-foliage',dict(roi=ROI,profile=leaf_order()[1],pairs=pairs,
          scope='Only the original light tests the reported cyan. Other pairs record appearance and do not test client parity.'))
if __name__=='__main__':compare()
