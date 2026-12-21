"""Calibrated archive experiment. Find a tiled surface, check geometry above it.
An archive is never connected to the controls. No area or target is supplied.
"""
from Field.ground import floors,candidates
from Field.material_match import query,SurfaceSearch
from Field.tile_search import GroundSearch,find
from Field.bundle import select,adjust,canonical
from Field.projected_search import check_list,observe
from Field import *

class GroundIndex:
    def __init__(self):
        started=time.perf_counter()
        self.sift=SurfaceSearch()
        self.ground=GroundSearch()
        self.init=scale(time.perf_counter()-started)

    def locate(self,sweep,budget=8.):
        start=time.perf_counter()
        rays,desc=query(sweep)
        ids,values=self.sift.match(desc)
        aligned=time.perf_counter()
        detail=dict(appearance=scale(aligned-start),surfaces=[])
        for f in floors(rays,ids,values,self.sift.material,self.sift.uv):
            if time.perf_counter()-start>budget-1.:break
            poses=candidates(f,self.sift.index)
            if not poses:continue
            details=dict(fit=f,instances=len(poses))
            hits=self.ground.score(poses,sweep)
            details.update(phases=len(hits),top=scale(hits[0].score),coarse=scale(time.perf_counter()-aligned))
            # Re-render near contenders. At most three local sections of map, never the entire world.
            chunks={}
            for h in hits[:28]:
                group=next((k for k,q in chunks.items()if math.dist(q[0][:3],h.eye)<80.),len(chunks))
                if group>=3:continue
                chunks.setdefault(group,[]).append([*h.eye,h.heading,0.])
            proposals=find(chunks,sweep,az=240,nlat=20)
            details['reranked']=len(proposals)
            if not proposals:continue
            detail['surfaces'].append(details)
            fix,scene,record=check_list(proposals,sweep,start,budget=budget,attempts=2)
            record.update(ground=detail)
            return fix,scene,record
        return None,None,dict(accepted=False,error='no unambiguous plane',ground=detail)

def replay(bank,case,seconds):
    began=time.perf_counter()
    images,heads,report=select(case,seconds)
    source=time.perf_counter()
    a,b,f,cal=adjust(images,heads)
    frames,az,pitch=canonical(images,a,b,f)
    sweep=observe(frames,calibrated=(az,pitch))
    calibrated=time.perf_counter()
    fix,scene,result=bank.locate(sweep)
    now=time.perf_counter()
    report.update(inference=result,archiveDecode=scale(source-began),calibration=cal,ready=bank.init,
               calibrationSeconds=scale(calibrated-source),compute=scale(now-source),fromFirstFrame=scale(now-source+report['seconds']),
               permitMotion=False)
    print(case,seconds,fix,'cal',report['calibrationSeconds'],'proc',report['compute'],'all',report['fromFirstFrame'],flush=True)
    write(RUNS/f'grip-{case:02d}-{seconds}.json',report)

if __name__=='__main__':
    bank=GroundIndex()
    for case,seconds in [(2,10),(2,22),(3,10)]:replay(bank,case,seconds)
