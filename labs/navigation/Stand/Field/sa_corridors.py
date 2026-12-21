"""Plan transitions outside shallow junctions and connect an outer parking position.

A candidate still has to clear the original road-footprint tests. The baseline
solution wins whenever it is safe, so verified roads do not change by default.
"""
from Field import *
from Field.sa_crossings import Crossings
from Field.sa_roads import check
from Field.sa_connectors import turn_lane
from Field.sa_dispatch import on_road,dispatch,Arc
from Field.sa_checks import samples
from Field.sa_clearance import shape,passes

def transitions(segments,finish):
    parts=[]
    for r in segments:
        if not r['dual']:continue
        lo,hi=r['start'],min(r['end'],finish)
        # A gentle side step is a continuation, not a simultaneous five-metre
        # lane jump. On a short connection stay on the inner right-hand lane.
        def inner(turn):return turn>0 or -55.<turn<0.
        enter=inner(r['entry']);leave=inner(r['exit'])
        n=int(enter)+int(leave)
        if n==2 and hi-lo<110.:continue
        if n:
            width=min(43.,(hi-lo-8.)/n-14.)
            if width<18.:continue
        else:width=0.
        begin=lo+14. if enter else lo
        full=begin+width if enter else lo
        end=hi-14. if leave else hi
        last=end-width if leave else hi
        if full>last:raise ValueError('Overlapping lane changes')
        parts.append(dict(lo=lo,begin=begin,full=full,last=last,end=end,hi=hi,offset=r['offset']))
    return parts

def join(line,bike,goal):
    _,start,source=on_road(line,bike)
    _,end,tail=on_road(line,goal)
    if start+80.>end:raise ValueError('No space for a merge')
    delta=source-1.28 if 1.95<=source<=7.6 else 0.
    final=5.17 if 8.15<tail<12.8 else 0.
    if delta==0. and final==0.:return line
    p,h,t=samples(line,.58,2.1)
    right=np.c_[np.sin(h),-np.cos(h),np.zeros(len(h))]
    def fade(a):
        u=(a/36.).clip(0,1)
        return 1.-u**3*(10.-15.*u+6.*u*u)
    d=delta*fade(t-start-2.5)+final*fade(end-t-10.)
    return Arc(p+d[:,None]*right)

class NetworkAlternatives(Crossings):
    def tapered(self,bike,goals):
        nodes=self.centre(bike,goals)
        ref,survey,segments=self.paint.trace(nodes,self.v,self.mesh)
        parts=transitions(segments,ref.total)
        line=turn_lane(self.mesh,ref,parts,min_straight=.24)
        links=sum((a,b)in self.paint.bridges for a,b in zip(nodes,nodes[1:]))
        return line,dict(revision=REV,nodes=[list(k)for k in nodes],sections=parts,kind='tapered',
                         bridgeSurvey=links,survey=self.paint.identity)

    def options(self,bike,goals):
        notes=[]
        for plan in (self.road,self.tapered):
            try:line,axis=plan(bike,goals)
            except ValueError as ex:
                notes.append(str(ex))
                if 'No legal turn' in str(ex):break
                continue
            yield line,axis
            try:new=join(line,bike,goals[-1])
            except ValueError as ex:notes.append(str(ex));continue
            if line is not new:yield new,dict(axis,parkingMerge=True)
        if notes:raise ValueError(', '.join(dict.fromkeys(notes)))

    def solve(self,nav,surface,origin,vehicles,goals):
        return self.propose(nav,surface,origin,vehicles,goals,diagnostic=False)

    def propose(self,nav,surface,origin,vehicles,goals,*,diagnostic):
        tic=time.perf_counter()
        check(origin,vehicles,goals)
        proposals=[];failed=[];used=0;fallback=None
        for i,bike in enumerate(vehicles):
            if xy(bike,origin)>25.:continue
            try:
                for line,axis in self.options(bike,goals):
                    used+=1
                    try:
                        path,ride,meta=dispatch(nav,surface,{'network':line},origin,[bike],goals)
                    except ValueError as ex:failed.append(str(ex));continue
                    meta.update(vehicleIndex=i,axis=axis,source='mobile directed links and paint survey')
                    report=shape(self,ride,meta)
                    if not passes(report):
                        from Field.sa_lineclear import repair
                        patched=repair(self,path,ride,meta,report)
                        if patched:
                            proposals.append(patched)
                            break
                        if fallback is None:fallback=(path,ride,meta)
                        continue
                    proposals.append((path,ride,meta))
                    break
            except ValueError as ex:failed.append(str(ex))
        if not proposals:
            if not fallback:raise ValueError('No connected road '+str(list(dict.fromkeys(failed))[:3]))
            if not diagnostic:raise ValueError('No plan passed the complete footprint check')
            path,ride,meta=fallback
        else:path,ride,meta=min(proposals,key=lambda x:x[2]['estimate'])
        meta.update(planning=scale(time.perf_counter()-tic),alternatives=len(proposals),considered=used)
        return path,ride,meta
