"""One original sensor input and a diagnostic render at the recovered pose.
No color transfer, warping, overlays or reference coordinates from a player.
"""
from Field.grip import *
from Field.refine import new_scene
import cv2

def make(index=2,seconds=10,views=(0,3)):
    file=RUNS/f'grip-{index:02d}-{seconds}.json'
    row=read(file)
    frames,_,check=select(index,seconds)
    if any(check[k]!=row[k]for k in check):raise ValueError('Different source')
    res=row['inference']
    if not res['accepted']:raise ValueError('No verified pose')
    cam=res['fix'];eyes=cam['eye'];scene=new_scene(eyes)
    cal=row['calibration'];items=[]
    for i in views:
        pitch=cam['pitch']+cal['pitch'][i]-np.median(cal['pitch'])
        bearing=cam['heading']+math.radians(cal['angles'][i])
        rgb=scene.view(np.asarray(eyes),bearing,pitch,w=640,h=360,focal=cal['focal'])[0]
        pairs=[]
        for label,im in [('sensor',frames[i]),('reference',rgb[:,:,::-1])]:
            target=RUNS/f'station-{label}-{i}.jpg'
            if target.is_symlink()or target.resolve()!=target.absolute():raise ValueError('Output redirect')
            if not cv2.imwrite(str(target),im,[cv2.IMWRITE_JPEG_QUALITY,96]):raise IOError(target)
            pairs.append(dict(image=target.name,bytes=target.stat().st_size,sha256=digest(target)))
        items.append(dict(view=i,frame=row['frames'][i],bearing=bearing,pitch=pitch,images=pairs))
    save('station-views',dict(inference=digest(file),source=row['sha256'],pose=cam,views=items,truth=False))

if __name__=='__main__':make()
