"""Diagnose interrupted lab captures without changing the registered site or scoring the retry as a first pass."""
from Field.sa_regions import *
from Field import sa_regions
import base64

class Watch(Camera):
    def __init__(self,page):
        super().__init__(page)
        self.since=time.perf_counter();self.last=None;self.calls=0
        self.gaps=[]
    def get(self):
        tic=time.perf_counter()
        self.calls+=1
        stats=[]
        while time.perf_counter()-tic<2.1:
            raw=self.page.evaluate('(s)=>window.readJourneyFrame(s)',self.serial)
            if raw:
                stats.append([raw['serial'],round(raw['age'])])
                self.serial=raw['serial']
                if raw['age']<168:
                    t=time.perf_counter()-max(0,raw['age'])*.001
                    im=cv2.imdecode(np.frombuffer(base64.b64decode(raw['jpeg']),np.uint8),1)
                    if im is None or im.shape!=(504,896,3):raise ValueError('Bad camera frame')
                    if self.last is not None and t-self.last>.25:
                        self.gaps.append([self.calls,scale(t-self.last),len(stats)])
                        print('stall',self.gaps[-1],flush=True)
                    self.last=t
                    return t,im
            self.page.wait_for_timeout(8)
        print('capture break',self.calls,scale(time.perf_counter()-self.since),stats[:3],status(self.page),flush=True)
        raise TimeoutError('No fresh frame in 2.1 s')

def diagnostic():
    jobs=register();issues=read(RUNS/(TAG+'-capture-issues.json'))
    results=[]
    for job in jobs:
        if (NATIVE/(job['id']+'-truth.json')).exists():continue
        fixture=read(SOURCE_GAME/'sphere-route.json')
        start=job['start'];fixture['start']=start;head=(np.asarray(start)+.4*bearing(job['yaw'])).tolist()
        leg=fixture['legs'][0];leg['path']=[start,head,fixture['vehicle']];leg['length']=length(leg['path'])
        setup=preset()[0];setup.update(scenario('regions',fixture,*job['light'],traffic_test=True)[0])
        entry=dict(id=job['id'],prior=sum(q['id']==job['id']for q in issues),complete=False)
        results.append(entry)
        obs=Observer()
        with run('range',overlay=setup,observe=obs,bone=True,materials=Ground())as page:
            page.keyboard.press('F8',delay=78);page.wait_for_timeout(800)
            select_lens(page,1);cam=Watch(page)
            try:
                cam.get();tic=time.perf_counter()
                frames,stamps,dt=photograph(page,cam)
            except (TimeoutError,ValueError)as ex:
                entry.update(error=str(ex),gaps=cam.gaps)
                image=NATIVE/(job['id']+'-interrupted.jpg')
                page.locator('#screen').screenshot(path=str(image),quality=84,timeout=4200)
                data=obs.export(cam.since)
                s=data['skeleton']
                entry['observations']=len(s)
                if s:entry['last']=s[-1]
                print('no packet',entry,flush=True)
            else:
                page.wait_for_timeout(170)
                save_packet(job['id'],frames,stamps,dt,obs,tic)
                entry.update(complete=True,seconds=dt,gaps=cam.gaps)
                print('retry',entry,flush=True)
    save(TAG+'-retries',dict(plan=digest(CONFIG),items=results))
    if all((NATIVE/f"{j['id']}-truth.json").exists()for j in jobs):capture_all(0,0)
if __name__=='__main__':diagnostic()
