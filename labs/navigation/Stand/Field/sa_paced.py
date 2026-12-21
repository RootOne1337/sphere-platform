"""Reduce paired key pulses on nearly straight, well-centred stretches."""
import math
from Field import scale
from Field.sa_damped import Damp


def delay(t,raw,active,impulse,speed,rate,course,follow,tangent,lateral,need,row):
    if not raw or speed<5.15 or abs(lateral)>.42 or abs(tangent)>.125:return
    if row.get('tight')or row.get('recover')or abs(row['peak'])>.034 or abs(follow)>.125:return
    if abs(need)>.119 or abs(course)>.139:return
    # A pulse of 60-95 ms can keep building for another quarter of a second.
    # Check the measured yaw before extending a key or reversing it.
    if active and abs(need)<.095:return 'single'
    if t-impulse<.141 and abs(need)<.098:return 'settle'
    if raw*course<0. and abs(need)<.080:return 'overshoot'
    if abs(lateral)<.25 and abs(need)<.044:return 'quiet'


class Paced(Damp):
    def flush(self):
        super().flush()
        self.impulse=-math.inf

    def steer(self,t,lag,speed,rate,course,follow,tangent,lateral,events,row):
        if t-self.stamp>.25:self.flush()
        before=(self.last,self.active,self.reversed)
        raw=super().steer(t,lag,speed,rate,course,follow,tangent,lateral,events,row)
        if raw is None:return
        mode=delay(t,raw,before[1],self.impulse,speed,rate,course,follow,tangent,lateral,row['steerPredict'],row)
        if mode:
            self.last,_,self.reversed=before
            self.active=0
            row.update(decided=0,withheld=raw,holdReason=mode)
            return 0
        if raw:self.impulse=t
        return raw
