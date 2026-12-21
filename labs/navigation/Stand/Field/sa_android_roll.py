"""An abrupt change of roll invalidates pedestrian tracking until the view is upright.

The latch describes camera geometry, not an action by a player. It cannot certify
a location. It only suppresses publication of poses and costly map retries.
"""
import math
import numpy as np


def orientation(h,p,r):
    front=np.array([math.cos(h)*math.cos(p),math.sin(h)*math.cos(p),math.sin(p)])
    right=np.array([math.sin(h),-math.cos(h),0.])
    down=np.cross(front,right)
    return np.column_stack((right*math.cos(r)+down*math.sin(r),down*math.cos(r)-right*math.sin(r),front))


def compose(pitch,roll,rotation):
    # The current relative rotation maps rays back to the previous camera.
    # Absolute heading cancels in a roll test. Pitch does not cancel.
    M=orientation(0.,pitch,roll)@rotation
    return math.atan2(-M[2,0],-M[2,1])


class Roll:
    def __init__(self):
        self.angle=0.
        self.tripped=False
        self.unobstructed=0
        self.certain=True

    def update(self,pitch,rotation):
        if rotation is None or rotation[1]<14:
            self.unobstructed=0
            if self.tripped:self.certain=False
            return self.tripped
        self.angle=compose(pitch,self.angle,rotation[0])
        if abs(self.angle)>math.radians(8.):
            self.tripped=True
            self.unobstructed=0
        elif self.tripped:
            if abs(self.angle)<math.radians(3.)and self.certain:
                self.unobstructed+=1
                if self.unobstructed>=3:self.tripped=False
            else:self.unobstructed=0
        return self.tripped

    def confirmed(self):
        if self.tripped:raise ValueError('A blocked camera cannot confirm movement')
        self.angle=0.
        self.certain=True
