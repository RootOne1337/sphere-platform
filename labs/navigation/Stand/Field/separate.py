"""Paired trial with two single-worker processes and at most one spare scene.
Avoid stalling Python's acquisition thread while a native scene hierarchy is built.
"""
from Field.visride import drive,Observer
from Field.tracker import Tracker,staged_scene,reference
from Field.stage_timing import split
from Field import *
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
import multiprocessing as mp

_current=None
@dataclass(frozen=True)
class TileRef:
    i:int
    generation:int

def preload(ref,target):
    global _current
    _current=None
    scene,spent=staged_scene(target)
    _current=(ref,scene)
    return ref,spent

def observe_area(ref,eye,h,pitch,width):
    if _current is None or _current[0]!=ref:raise RuntimeError('Stale area')
    return reference(_current[1],eye,h,pitch,width)

class Slots:
    def __init__(self,parent):
        self.parent=parent;self.version=0
        self.work=[ProcessPoolExecutor(max_workers=1,mp_context=mp.get_context('spawn'))for _ in range(2)]
        for pool in self.work:pool.submit(os.getpid)
    def submit(self,func,target):
        if func is not staged_scene:raise ValueError('Unsupported stage')
        active=self.parent.scene
        i=1-active.i if isinstance(active,TileRef)else 0
        self.version+=1
        ref=TileRef(i,self.version)
        return self.work[i].submit(preload,ref,target)
    def shutdown(self,**kwargs):
        self.parent=None
        for pool in self.work:pool.shutdown(**kwargs)

class Isolated(Observer):
    def __init__(self,fix,scene,width,slots=None):
        super().__init__(fix,scene,width,prefetch=False)
        self.loader=slots or Slots(self)
        self.loader.parent=self
    def render(self,eye,h,width):
        if not isinstance(self.scene,TileRef):return super().render(eye,h,width)
        return self.loader.work[self.scene.i].submit(observe_area,self.scene,eye,h,self.pitch,width)

def warm_drive(*args,**kwargs):
    from functools import partial
    ready=Slots(None)
    try:
        return drive(*args,observer_factory=partial(Isolated,slots=ready),**kwargs)
    finally:
        ready.shutdown(wait=True,cancel_futures=True)

if __name__=='__main__':
    tag='warmed-dock-0-day'
    warm_drive('dock-0','day',tag,seed=612)
    split(tag)
