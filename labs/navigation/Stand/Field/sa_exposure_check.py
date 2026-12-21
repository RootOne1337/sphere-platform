"""Investigate a zero light level without moving the test site or rewriting its first packet."""
from Field.sa_regions_retry import Watch
from Field.sa_regions import *
import re

def info(im):
    return dict(width=im.shape[1],height=im.shape[0],mean=scale(im.mean()),peak=int(im.max()),
                black=scale(np.mean(im.max(2)==0)))

def inspect(name,job,backend='webgpu',*,alt=0.,surface=False):
    if not re.fullmatch('[a-z0-9-]+',name):raise ValueError(name)
    target=RESULTS/f'summary-sa-exposure-{name}.json'
    if target.exists():raise FileExistsError(target)
    fixture=read(SOURCE_GAME/'sphere-route.json')
    start=np.array(job['start'])
    start[2]+=alt
    head=(start+.4*bearing(job['yaw'])).tolist()
    fixture['start']=start.tolist()
    leg=fixture['legs'][0];leg['path']=[fixture['start'],head,fixture['vehicle']];leg['length']=length(leg['path'])
    setup=preset()[0]
    setup.update(scenario('regions',fixture,*job['light'],traffic_test=True)[0])
    obs=Observer()
    samples=[]
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground(),backend=backend,surface=surface)as page:
        cam=Watch(page)
        origin=time.perf_counter()
        def measure(mode):
            t,im=cam.get()
            display=cv2.imdecode(np.frombuffer(page.locator('#screen').screenshot(timeout=5300),np.uint8),1)
            row=dict(mode=mode,at=scale(t-origin),sensor=info(im),display=info(display))
            print('LEVEL',mode,row['sensor']['mean'],row['display']['mean'],flush=True)
            samples.append(row)
        page.keyboard.press('F8',delay=78)
        page.wait_for_timeout(800)
        measure('first person')
        select_lens(page,1)
        measure('wide lens')
        page.wait_for_timeout(2250)
        measure('after streaming')
        page.wait_for_timeout(4250)
        measure('after delay')
        log=obs.export(origin)
        final=status(page)
    write(target,dict(site=job['id'],surface=surface,backend=backend,alt=alt,light=job['light'],observations=samples,
                      eye=log['skeleton'][-1][13:16],state=final[:4],
                      limits='Diagnostic only. Uses a known site after grading to compare the frame sensor and the visible canvas. No movement or reprojection.'))

if __name__=='__main__':
    name,series,site=sys.argv[1:4]
    job=read(RESULTS/f'summary-sa-districts-{int(series):02d}.json')['plan'][int(site)]
    inspect(name,job,backend=sys.argv[4]if len(sys.argv)>4 else 'webgpu',alt=float(sys.argv[5])if len(sys.argv)>5 else 0.,surface='--surface' in sys.argv)
