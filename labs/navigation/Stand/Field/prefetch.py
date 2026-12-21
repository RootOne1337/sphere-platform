"""Paired timing trial and a stationary loss-of-camera control."""
from Field.visride import drive
from Field.stress import run_trial,Blackout
from Field import *
def performance(base,tag):
    a=read(RUNS/(base+'.json'));b=read(RUNS/(tag+'.json'))
    table=[]
    for r in (a,b):
        if r['result']!='arrived':raise RuntimeError('Unfinished trial')
        updates=np.load(RUNS/(r['id']+'-observations.npz'))['events']
        table.append(dict(id=r['id'],samples=len(updates),rate=r['rate'],seconds=r['seconds'],timing=stats(updates[:,9]),
             overBudget=int((updates[:,9]>1/r['rate']).sum()),mapLoads=r['meshRefresh'],wait=r.get('cacheWait'),
             maxXY=r['xyError']['max'],goal=r['goal'],trace=r['trace']['sha256']))
    print(table,flush=True)
    save('prefetch',table)

if __name__=='__main__':
    run_trial('open-lake-10','day','visual-blackout-halt',seed=812,duration=25,camera_factory=Blackout)
    drive('dock-0','day','prefetch-dock-0-day',seed=612)
    performance('climb-dock-0-day','prefetch-dock-0-day')
