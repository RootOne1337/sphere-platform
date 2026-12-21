"""Measure host and video timing from the supported camera stream alone."""
from Field.sa_pilot import TRACK,time,base64,cv2,np,math
from Field import scale


def camera_script():
    code=TRACK.replace('448','896').replace('252','504')
    for before,after in [
        ('function frame(now) {','let sensor = null; function frame(now, meta) {'),
        ('last = now;',"""last = now;
        sensor = {media: meta.mediaTime, capture: meta.captureTime ?? null,
                  shown: meta.presentationTime, callback: now, number: meta.presentedFrames};"""),
        ('serial, age: performance.now()-last,','serial, sensor, sampled: performance.now(), age: performance.now()-last,')]:
        if code.count(before)!=1:raise RuntimeError('Unsupported upstream video gateway')
        code=code.replace(before,after)
    return code


def synchronize(page):
    pairs=[]
    for _ in range(7):
        a=time.perf_counter()
        stamp=page.evaluate('()=>performance.now()')
        b=time.perf_counter()
        pairs.append((b-a,.5*(a+b)-stamp*.001))
    return min(pairs)


class Measured:
    def __init__(self,page):
        self.page=page
        self.serial=0
        self.window,self.zero=synchronize(page)
        self.observations=[]
        page.evaluate(camera_script())

    def get(self):
        for i in range(32):
            start=time.perf_counter()
            packet=self.page.evaluate('(s)=>window.readJourneyFrame(s)',self.serial)
            end=time.perf_counter()
            if packet and packet['serial']>0:
                self.serial=packet['serial']
                if packet['age']<168:
                    stamp=end-max(0.,packet['age'])*.001
                    im=cv2.imdecode(np.frombuffer(base64.b64decode(packet['jpeg']),np.uint8),1)
                    if im is None or im.shape!=(504,896,3):raise ValueError('Bad camera frame')
                    record=dict(packet['sensor'])
                    record.update(begin=start,end=end,stamp=stamp,zero=self.zero,
                        roundtrip=scale(self.window),read=packet['sampled'],lag=scale(end-start))
                    self.observations.append(record)
                    return stamp,im
            self.page.wait_for_timeout(9)
        raise TimeoutError('No fresh frame')
