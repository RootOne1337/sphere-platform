"""Paired repeat at the same origin. Persist exactly the 8 input frames on a failed retry."""
from Field.stereo import Atlas,locate_3d
from Field.separate import warm_drive
from Field import *
import cv2

def instrumented(index,images):
    fix,scene,record=locate_3d(index,images)
    if not record['accepted']:
        p=RUNS/'unresolved-drive.npz'
        if not p.exists():
            np.savez_compressed(p,**{'im'+str(i):x for i,x in enumerate(images)})
            record['evidence']=digest(p)
    return fix,scene,record

if __name__=='__main__':
    b=Atlas()
    warm_drive('outer-long','day','depth-outer-long-day',seed=610,bank=b,detector=instrumented)
