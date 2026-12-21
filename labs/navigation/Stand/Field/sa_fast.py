"""Overlap the metre-grid geometry test with independent district retrieval.

This module takes a calibrated live sweep and a resident bank. It has no access to the
vehicle inventory, route, district list, time, weather or the capture's evaluation log.
"""
import math
import time
from concurrent.futures import ThreadPoolExecutor,Future
from threading import Event

import numpy as np
from Field import angle,scale
from Field.sa_global import collect,prove,separated,longitudinal,repeat_check,consensus,shortlist
from Field.sa_focus import plane,unique,order_set,LAT,FINE,spaced,ring,grid

def fine(scene,sw,src):
    other=unique(np.vstack([src['slope'][:206],src['scaled'][:90],
                       src['hedges'][:75],src['nedges'][:60]]),398)
    v,e,_=order_set(scene,sw,other,144,LAT)
    return v

def coarse(scene,sw,peaks):
    seeds=spaced(peaks,10,1.8,5.)
    options=plane(scene,grid(seeds,ring(1.34,True)))
    v,t,_=order_set(scene,sw,options,320,FINE[::2],1)
    ranked=np.stack([v[np.argsort(-t[:,i])[:13]]for i in [0,3,5]],1)
    return spaced(ranked.reshape(-1,6),10,.47,3.)

class Verification:
    def __init__(self,bank,sw,budget):
        self.start=time.perf_counter()
        self.bank,self.sw=bank,sw
        self.budget=budget
        self.seen=[];self.attempts=[];self.progress=[];self.detail={}
        self.fix=None
        self.stop=Event()
    def left(self):
        return self.budget-(time.perf_counter()-self.start)
    def stage(self,name,rows,n,minimum=-5):
        scene=self.bank.scene;sw=self.sw
        before=self.left()
        for row in rows[:n]:
            if self.fix or self.left()<.38:break
            if row[4]<minimum:continue
            if any(math.dist(q[:3],row[:3])<.17 and abs(angle(q[3]-row[3]))<.018 for q in self.seen):continue
            self.seen.append(row)
            result=prove(scene,sw,row)
            result['kind']=name
            separated(scene,sw,result)
            longitudinal(scene,sw,result)
            repeat_check(scene,sw,result)
            self.bank.evidence(sw,result)
            self.attempts.append(result)
            if result['accept']:
                # Use the same quality floor as the first frame of the real controller.
                check=result['test']['checks'][-1]
                if not check or check['ratio']<.86 or check['residual']>.40:
                    result.update(accept=False,driveQuality=False)
                    continue
                self.fix={k:result['test'][k] for k in ('eye','heading','pitch')}
                self.stop.set()
        self.progress.append(dict(stage=name,at=scale(self.budget-self.left()),duration=scale(before-self.left()),count=len(self.seen)))
    def answer(self):
        return self.fix,self.bank.scene if self.fix else None,dict(accepted=bool(self.fix),fix=self.fix,
             attempts=self.attempts,stages=self.progress,sampling=self.detail,elapsed=scale(self.budget-self.left()))

def search(bank,sw,budget=5.56):
    trial=Verification(bank,sw,budget)
    scene=bank.scene;stage=trial.stage;left=trial.left
    # The compact descriptors and the broad map use separate queues. Join all workers
    # on success as well as failure, so an old query cannot leak into the next call.
    calibrated=getattr(bank,'calibrated',None)
    with ThreadPoolExecutor(max_workers=3 if calibrated else 2)as pool:
        future=pool.submit(bank.material.search,sw)
        data,info=bank.supplement(sw)
        peaks=Future()
        def broad():
            try:return collect(bank,sw,stop=trial.stop,peaks=peaks.set_result)
            finally:
                if not peaks.done():peaks.set_result(None)
        worker=pool.submit(broad)
        fitted=pool.submit(calibrated,sw,trial.stop) if calibrated else None
        t=left()
        fast=bank.rank(sw,data,{})
        trial.detail.update(angular=info,denseRank=scale(t-left()))
        stage('metre',fast,6,.090)
        if fitted and not trial.fix and left()>1.05:
            from Field.sa_adaptive import mix,expand,local_details
            groups,info=fitted.result()
            trial.detail['calibration']=info
            stage('camera signatures',mix(groups,5),5)
            if not trial.fix and left()>1.35:
                details=local_details(scene,sw,groups,data['skyline'])
                stage('camera detail',details,6)
                groups=[details,*groups]
            if not trial.fix and left()>1.28:
                stage('camera neighbours',expand(scene,sw,groups),7)
        if not trial.fix and 'skyline'in data and left()>1.35:
            from Field.sa_district_search import skyline
            places=data['skyline']
            stage('horizon peaks',places,3)
            if not trial.fix and left()>1.10:
                stage('horizon detail',skyline(scene,sw,places),6)
        if not trial.fix and len(fast) and left()>1.70:
            # A broad colour and edge match can lie several metres away on a
            # repeating road. Re-test its neighbourhood without using mission data.
            from Field.sa_district_search import extend
            strong=fast
            if 'skyline'in data:
                strong=np.vstack((fast[:3],data['skyline'][:6],fast[3:]))
            stage('districts',extend(scene,sw,strong),5,.078)
        if not trial.fix and left()>1.35:
            # Search a second radius as well. Corridors can have a strong neighbouring
            # peak up to two metres away with the right heading and the wrong phase.
            stage('dense neighbours',coarse(scene,sw,fast),5,.125)
        try:points,surface=future.result()
        except ValueError as ex:
            if str(ex)!='No visual features':raise
            points=[];surface=dict(unavailable=True)
        trial.detail.update(surface=surface)
        if not trial.fix and len(points)and left()>.66:
            v,_,_=order_set(scene,sw,points,144,LAT)
            stage('surface',v,2,.135)
        early=peaks.result()
        if not trial.fix and early is not None and left()>.63:
            anchors=fine(scene,sw,early)
            stage('fine bearings',anchors,3,.195)
            if not trial.fix and left()>.61 and anchors[0,4]>.148:
                stage('sparse neighbours',coarse(scene,sw,anchors[:14]),5,.108)
        raw=worker.result()
    if trial.fix:return trial.answer()
    first,rows,details,src=raw
    trial.detail.update(details)
    stage('reproject',rows,1)
    if not trial.fix and left()>.71:
        v,s,_=consensus(src)
        trial.detail['votes']=scale(s[0])
        ranked=shortlist(scene,sw,src,v[0])
        stage('votes',ranked,4,.122)
    if not trial.fix and left()>.77:
        # Distinct headings can survive only in the second grid on textureless highways.
        stage('reserve',fast[6:],5,.084)
        stage('second',rows[1:],5)
    return trial.answer()

def replay(version,names):
    from Field.sa_metre_pose import AllWeather,warm
    from Field.sa_campaign import decide_case
    from Field.sa_benchmark import summarize
    from contextlib import closing
    with closing(AllWeather())as bank:
        warm(bank)
        for key in names:decide_case(bank,key,version,search)
    return summarize(version,names)

if __name__=='__main__':
    import sys
    replay(sys.argv[1],sys.argv[2:]or [f'hold-{k:02d}'for k in range(24)])
