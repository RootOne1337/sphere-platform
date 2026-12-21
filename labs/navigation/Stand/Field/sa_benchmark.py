"""Replay a blind sweep first. Use the held-out engine observer only for subsequent scoring."""
from Field.sa_sweep import *
import re

FIRST=('yard','town','central','outskirts','north','rural','center4')

def replay(bank,search,name,version,budget=5.6):
    if not all(re.fullmatch('[a-z0-9-]+',part)for part in (name,version)):raise ValueError('Bad packet identifier')
    dest=NATIVE/f'{name}-{version}.json'
    if dest.exists():raise FileExistsError(dest)
    tic=time.perf_counter()
    frames,stamps=packet(name)
    sweep,cal=prepare(frames,stamps)
    _,_,response=search(bank,sweep,budget=budget)
    duration=scale(time.perf_counter()-tic)
    write(dest,dict(preparation=cal,time=duration,response=response))
    print(name,duration,response['accepted'],len(response['attempts']),flush=True)

def grade(name,version):
    decision=NATIVE/f'{name}-{version}.json'
    trace=read(decision)
    truth=read(NATIVE/f'{name}-truth.json')
    if digest(NATIVE/f'{name}-ring.npz')!=truth['source']:raise ValueError('Different input')
    q=next(s for s in truth['skeleton']if s[0]>=0)
    if not q[12]and trace['response']['fix']:raise ValueError('Accepted result without an attached camera')
    xyz=q[13:16];yaw=math.atan2(q[17],q[16])
    res=trace['response'];pos=res['fix'];total=scale(trace['time']+truth['seconds'])
    item=dict(id=name,packet=truth['source'],decision=digest(decision),scan=truth['seconds'],processing=trace['time'],combined=total,
              accepted=bool(pos),calibration=trace['preparation']['coverageGap'],bridged=trace['preparation'].get('bridged',0),
              attempts=len(res['attempts']),accurate=False,onTime=False,driveQuality=False)
    if not q[12]:item['captureFailure']='No attached camera'
    if pos:
        metres=xy(pos['eye'],xyz)
        deg=math.degrees(abs(angle(pos['heading']-yaw)))
        last=res['attempts'][-1]['test']['checks'][-1]
        ok=bool(metres<=2 and deg<=5)
        item.update(error=scale(metres),vertical=scale(abs(pos['eye'][2]-xyz[2])),degrees=scale(deg),
                    driveQuality=bool(last['ratio']>=.86 and last['residual']<=.40),
                    ratio=last['ratio'],residual=last['residual'],inliers=last['inliers'],accurate=ok,onTime=ok and total<=10.)
    return item

def summarize(version,names=FIRST):
    group=[grade(name,version)for name in names]
    summary=dict(version=version,packets=len(group),resolved=sum(p['accurate']for p in group),
        onTime=sum(p['onTime']for p in group),wrong=sum(p['accepted']and not p['accurate']for p in group),
        rejected=sum(not p['accepted']for p in group),trials=group,
        captureFailures=sum('captureFailure'in p for p in group),
        timelyAtDriveQuality=sum(p['onTime']and p['driveQuality']for p in group),
        limits='Diagnostic replay. Warm map. Sum of actual camera scan and later replay including frame decoding. XY <= 2 m and heading <= 5 deg. No Android or navigation claim.')
    save('sa-global'if version=='world1'else 'sa-global-'+version,summary)
    print(version,summary['resolved'],summary['wrong'],summary['onTime'])
    for p in group:print(p['id'],p['combined'],p.get('error'),p.get('degrees'))
    return summary

if __name__=='__main__':summarize('world1')
