"""Bounded causal input buffer for the beginning of a camera turn.

The game can finish drawing the initial view while the camera remains
stationary. Keep sharp alternatives in memory only, and use at most one
replacement for an endpoint. This never contributes an additional bearing.
"""
from collections import deque
from contextlib import contextmanager,closing
import math
import cv2
import numpy as np
from Field import scale
from Field.archive import sample,pair


def focus(im):
    x=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(x,cv2.CV_32F).var())


class Buffer:
    def __init__(self,source,step):
        self.items=deque(maxlen=144)
        self.source=source
        self.step=step
        self.next=0.

    def __iter__(self):return self

    def __next__(self):
        for j,t,im in self.source:
            score=focus(im)
            # At most one extra candidate per 50 ms interval, under 96 MiB.
            if self.items and int(t*20)==int(self.items[-1][1]*20):
                if score>self.items[-1][0]:self.items[-1]=(score,t,j,im)
            else:self.items.append((score,t,j,im))
            if t>=self.next:
                self.next=t+self.step
                return j,t,im
        raise StopIteration

    def refine(self,best,orb,matcher):
        first,then,source,anchor=best[0]
        before=focus(anchor)
        def feature(im):
            k,d=orb.detectAndCompute(cv2.cvtColor(im,cv2.COLOR_BGR2GRAY),None)
            return np.array([q.pt for q in k]),d
        options=[q for q in self.items if then+.06<=q[1]<=min(then+.66,best[-1][1])
                    and q[0]>max(9.,before*1.38)]
        if not options:return None,None
        raw=feature(anchor)
        for sharp,t,j,im in sorted(options,key=lambda q:-q[0])[:5]:
            corr=pair(raw,feature(im),matcher,201.)
            if corr is None:continue
            rot=cv2.Rodrigues(corr[0])[0].reshape(-1)
            if np.linalg.norm(rot)>math.radians(2.4):continue
            # Keep all the remaining bearings and timestamps. Do not lose
            # an independently useful view between the two exposures.
            if any(abs(q[0]-first)>=4. for q in best[1:]if q[1]<=t):continue
            return im,dict(initial=source,replacement=j,interval=scale(t-then),
                     offset=scale(-rot[1]),
                     angle=scale(math.degrees(np.linalg.norm(rot))),improvement=scale(sharp/max(1.,before)))
        return None,None


@contextmanager
def frames_for(path,step,settle):
    # Some recordings contain two packets at t=0. An identical timestamp
    # cannot count as a second observation. Retain the first exposure only.
    with closing(sample(path,step=1.e-6 if settle else step))as frames:
        yield Buffer(frames,step)if settle else frames
