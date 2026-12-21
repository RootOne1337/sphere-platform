"""Visual start, then sidewalk planning using only the estimated position and user goals."""
from Field.trails import Paths,SCENARIOS,number,pavement
from Field.viswalk import run_trial
from Field.stereo import Atlas,locate_3d
from Field import *

def mission(center,destinations,*,envelope=False):
    def plan(nav,estimate):
        safety={}
        with pavement(nav)as surface:
            network=Paths(nav,surface,center)
            if envelope:
                from Field.footprint import route_plan
                path,checks,mask=route_plan(nav,surface,network,[estimate,*destinations])
                if path is None:raise ValueError('No verified path for all destinations')
                guide,marks=path
                safety=dict(checks=checks,mask=mask)
            else:guide,marks=network.plan([estimate,*destinations])
        return guide,marks,dict(start=estimate,goals=destinations,cells=len(network.points),
                     roadFree=True,source='camera + destinations',originError=scale(xy(estimate,guide.p[0])),**safety)
    return plan

def repeat(index,bank,profile=None):
    k,n,weather=next(row for row in SCENARIOS if row[0]==index)
    name=number(k,n);fixture=read(RUNS/f'{name}.json')
    create=mission(fixture['design']['center'],fixture['request'][1:],envelope=k in (2,4,18))
    variant=profile or weather
    run_trial(name,variant,f'live-{name}-{variant}',seed=7300+k,bank=bank,detector=locate_3d,planner=create)

if __name__=='__main__':
    atlas=Atlas()
    for i in list(map(int,sys.argv[1:]))or[1,14,22]:repeat(i,atlas)
