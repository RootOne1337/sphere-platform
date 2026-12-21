from Field.sa_shuttle import *
from Field import sa_wide
from Field.sa_capture_clock import Measured
from Field.sa_bike import TILT
from Field import sa_approach as matcher
from Field.sa_vision import alignment
import psutil


def collect(tag,source,start,metres,hour=23,weather=8):
    """Fixed inputs on a local exercise. Store no gameplay video, only the bounded camera samples."""
    if not re.fullmatch('[a-z0-9-]+',tag)or not re.fullmatch('delivery-[a-z0-9-]+',source):raise ValueError(tag)
    dest=NATIVE/f'{tag}-sample.npz'
    if dest.exists()or (NATIVE/f'{tag}-sample.json').exists():raise FileExistsError(tag)
    route,line=section(source,start,metres)
    setup=preset()[0];setup.update(scenario('diagnostic',route,hour,weather,traffic_test=True)[0])
    obs=Observer()
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground())as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(720);select_lens(page,1)
        cam=WideCamera.__new__(WideCamera)
        cam.profile=1;cam.riding=False;cam.raw=Measured(page)
        cam.get();page.keyboard.press('f',delay=122);page.wait_for_timeout(3400)
        cam.riding=True;cam.get()
        origin=time.perf_counter()
        data,images=sample(page,cam,7.5,origin)
        page.wait_for_timeout(270)
        log=obs.export(origin)
        stamps=cam.raw.observations[-len(images):]
    s=np.asarray([u for u in log['skeleton']if u[0]>=0])
    if not len(s) or not (s[:,11]==1).all():raise RuntimeError('No valid scooter trial')
    data.update(name=tag,source=source,start=start,path=line.p,hour=hour,weather=weather,stamps=stamps,zero=origin)
    np.savez(dest,**{'v%d'%i:cv2.imencode('.png',a,[cv2.IMWRITE_PNG_COMPRESSION,1])[1]for i,a in enumerate(images)})
    write(NATIVE/f'{tag}-sample.json',data)
    write(NATIVE/f'{tag}-observer.json',log)
    print(tag,len(images),dest.stat().st_size,stamps[4],flush=True)


if __name__=='__main__':collect(sys.argv[1],'delivery-midnight',8.,84.)
