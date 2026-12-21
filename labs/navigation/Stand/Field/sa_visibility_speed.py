"""Lower speed before the distance between reliable observations becomes too long."""
from collections import deque
from Field import np,scale


class Pace:
    def __init__(self):
        self.history=deque(maxlen=13)
        self.adapt=False
        self.start=None
        self.since=0.

    def observe(self,row,dark,lag):
        t=row['t']
        if self.start is None:self.start=t
        self.history.append((t,dark,row['accepted'],min(.23,max(0.,lag))))
        if not row['accepted']:self.since=t
        if len(self.history)<6:
            if dark:self.adapt=True
        else:
            night=sum(d for _,d,_,_ in self.history)
            if night>=5:self.adapt=True
            if night<=1:self.adapt=False

    def request(self,row,desired,twist,rot):
        if not self.adapt:return desired
        t=row['t']
        observations=sum(int(not good)for u,_,good,_ in self.history if t-u<.85)
        recent=[elapsed for u,_,good,elapsed in self.history if t-u<=.84]
        delay=float(np.mean(recent))if recent else .09
        # The next image is new evidence only after the control loop has completed.
        cap=min(6.10,.60/max(.085,delay))
        if t-self.start<2.1:cap=min(cap,4.52)
        if observations or t-self.since<.95:cap=min(cap,4.32)
        if observations>=2 or abs(rot)>.60:cap=min(cap,3.55)
        if abs(twist)>.095:cap=min(cap,3.82)
        cap=max(3.35,cap)
        row.update(visibilityLimit=scale(cap),delayMean=scale(delay),recentMisses=observations)
        return min(desired,cap)
