"""One resident map, shared by analytic and learned panoramic queries.

Retain the same geometric verification as the full search. The verifier is
blind to itinerary, time, weather and the recorded camera position.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
import math
import sys
import time

import cv2
import numpy as np

from Field import digest,scale
from Field.sa_adaptive import Adaptive,WEIGHTS,get_weights,local_details,mix,expand
from Field.sa_fast import Verification,coarse
from Field.sa_fold import Fold
from Field.sa_district_search import extend,skyline
from Field.sa_separation import volumes
from Field.sa_twins import twins
from Field.sa_split_mesh import SplitRays
from Field.sa_split_index import Overlay,INFO
from Field.sa_resident import resident
from Field.sa_wide import LiveSweep,F,OPTICS,remap


def _device():
    return Fold(overlay=Overlay(),skyline=True)


class Compact:
    # Intentionally do not invoke Global or set up its ancillary indexes.
    calibrated=Adaptive.calibrated
    supplement=Adaptive.supplement
    rank=Adaptive.rank
    def evidence(self,sw,out):
        Adaptive.evidence(self,sw,out)
        if out.get('accept')or out.get('twins')or out.get('collision')or not out.get('hold'):return
        from Field.sa_census import verify
        from Field.sa_twins import challenge
        verify(self.scene,sw,out)
        if out.get('accept'):challenge(self.scene,sw,out)

    def __init__(self):
        started=time.perf_counter()
        memory=resident()
        self.state=get_weights()
        self.scene=None
        self.metre=None
        try:
            with ThreadPoolExecutor(max_workers=1)as executor:
                gpu=executor.submit(_device)
                self.scene=SplitRays()
                volumes()
                twins()
                self.metre=gpu.result()
            self.eyes=self.metre.eyes
            self.deviceBytes=self.metre.bytes
            self.init=scale(time.perf_counter()-started)
            self.load=dict(gpuBytes=self.deviceBytes,cpuGrowthMiB=resident()-memory,
                       mapLoad=self.init,metreLoad=self.metre.seconds,stations=len(self.eyes),
                       patched=self.metre.rebound)
            print('single map',self.load,flush=True)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.scene is not None:
            self.scene.close()
            self.scene=None
        self.metre=None

    def locate(self,sw):
        return search(self,sw)


def warm(bank):
    # No site, angle or reference from the test set. Exercise all three
    # channels and the ray projector, including first-use compilation.
    t=time.perf_counter()
    rng=np.random.default_rng(81490)
    frames=[rng.integers(16,202,(360,640,3),dtype='u1')for _ in range(16)]
    az=-np.arange(16)*math.tau/16
    field,pitch=OPTICS[1]
    converted=[cv2.remap(im,*remap(640,360,field,pitch,pitch,F),cv2.INTER_LINEAR)for im in frames[::2]]
    sw=LiveSweep(converted,az[::2]);sw.pitch=pitch;sw.original=frames,az
    sw.focal640=320./math.tan(math.radians(.5*field))
    data,_=bank.supplement(sw)
    with ThreadPoolExecutor(max_workers=1)as executor:
        other=executor.submit(bank.calibrated,sw,Event())
        rows=bank.rank(sw,data,{})
        groups,_=other.result()
    if not len(rows)or not np.isfinite(rows).all()or not all(len(g)for g in groups):
        raise ValueError('Map readiness failed')
    bank.scene.view(rows[0,:3].astype('f'),0.,pitch,w=192,h=108,focal=sw.focal640*.30)
    bank.init=scale(bank.init+time.perf_counter()-t)
    bank.load['ready']=bank.init
    print('single map warm',bank.init,flush=True)


def search(bank,sw,budget=5.56):
    trial=Verification(bank,sw,budget)
    scene=bank.scene;stage=trial.stage;left=trial.left
    trial.detail['map']=bank.load
    data,info=bank.supplement(sw)
    with ThreadPoolExecutor(max_workers=1)as pool:
        fitted=pool.submit(bank.calibrated,sw,trial.stop)
        t=left()
        fast=bank.rank(sw,data,{})
        trial.detail.update(angular=info,denseRank=scale(t-left()))
        stage('metre',fast,6,.090)
        if trial.fix or left()<.40:
            trial.stop.set()
            fitted.result()
            return trial.answer()
        groups,info=fitted.result()
    trial.detail['calibration']=info
    stage('camera signatures',mix(groups,5),5)
    learned=groups[1]
    if not trial.fix and left()>1.05:
        details=local_details(scene,sw,groups,data['skyline'])
        stage('camera detail',details,6)
        groups=[details,*groups]
    if not trial.fix and left()>.94:
        stage('camera neighbours',expand(scene,sw,groups),7)
    if not trial.fix and left()>1.01:
        stage('camera districts',extend(scene,sw,learned),6)
    if not trial.fix and left()>.96:
        places=data['skyline']
        stage('horizon peaks',places,3)
        if not trial.fix and left()>.86:
            stage('horizon detail',skyline(scene,sw,places),6)
    if not trial.fix and len(fast)and left()>1.1:
        strong=np.vstack((fast[:3],data['skyline'][:6],fast[3:]))
        stage('districts',extend(scene,sw,strong),5,.078)
    if not trial.fix and left()>.72:
        stage('dense neighbours',coarse(scene,sw,fast),5,.125)
    if not trial.fix and left()>.5:
        stage('reserve',fast[6:],5,.084)
    return trial.answer()


def evaluate(version,source):
    from Field.sa_paired import evaluate as paired
    from Field.sa_horizon_cohort import source as latest,earlier
    from Field.sa_paired import configuration as original
    config,prefix={'original':(original,'pair'),'development':(earlier,'trial'),'latest':(latest,'climate')}[source]
    get_weights()
    paired(version,method=search,bank_class=Compact,warm=warm,config=config,prefix=prefix,
           external=dict(overlay=digest(INFO),calibration=WEIGHTS))
    get_weights()


def cases(version,keys):
    from Field.sa_campaign import decide_case
    from Field.sa_benchmark import summarize
    with closing(Compact())as bank:
        warm(bank)
        for key in keys:decide_case(bank,key,version,search)
    return summarize(version,keys)


if __name__=='__main__':
    if sys.argv[1]=='cases':cases(sys.argv[2],sys.argv[3:])
    else:evaluate(sys.argv[2],sys.argv[1])
