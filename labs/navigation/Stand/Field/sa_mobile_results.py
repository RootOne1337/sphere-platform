"""Join the recorded search responses with archive evidence only after every decision."""
from Field import *
import re

def report(tag,version):
    if not all(re.fullmatch('[a-z0-9-]+',s)for s in (tag,version)):raise ValueError('Inputs')
    src=CACHE/f'mobile-sweep-{tag}.json'
    answers=CACHE/f'mobile-answers-{tag}-{version}.json'
    data=read(src)
    records=read(answers)
    if records['query']!=digest(src):raise ValueError('Changed images')
    responses={r['index']:r for r in records['records']}
    rows=[]
    for item in data['cases']:
        k=item['index']
        row=dict(index=k,accepted=False)
        if 'calibration'not in item:row.update(reason=item['reason'])
        else:
            pred=responses.pop(k)
            proof=pred['proof']
            position=proof['fix']
            start=item['origin']['times'][0]
            elapsed=scale(pred['total']+(start if data['opening']else 0.))
            row.update(accepted=bool(position),fix=position,start=start,elapsed=elapsed,span=pred['duration'],
                rank=pred['rank'],calibration=pred['calibration'],checks=proof['elapsed'],proposals=proof['seen'],
                input=item['origin'],angle=item['calibration']['coverage'],domain=scale(pred['coverage']))
            row['reason']='multiple raw bearings'if position else 'unconfirmed'
        rows.append(row)
    if responses:raise ValueError('Unexpected response')
    return dict(opening=bool(data['opening']),count=len(rows),duration=data['duration'],warmStart=records['init'],
                inputs=digest(src),evidence=digest(answers),considered=len(records['records']),
                accepted=sum(v['accepted']for v in rows),
                timely=sum(v['accepted']and v['elapsed']<=10. for v in rows),rows=rows)

def run(version,tags):
    out=RESULTS/f'summary-sa-mobile-{version}.json'
    if out.exists():raise FileExistsError(out)
    groups=[report(t,version)for t in tags]
    # Compare independent clips. No previous reference position enters the decision.
    matches=[]
    for r in groups:
        rows=[v for v in r['rows']if v['accepted']]
        for i,v in enumerate(rows):
            for w in rows[:i]:
                d=xy(v['fix']['cameraXYZ'],w['fix']['cameraXYZ'])
                if d<25:
                    matches.append(dict(opening=r['opening'],first=v['index'],second=w['index'],metres=scale(d)))
        print(r['opening'],r['count'],r['accepted'],[(q['index'],q['elapsed'])for q in rows])
    write(out,dict(groups=groups,version=version,near=matches,permitMotion=False,
        scope='Global 3,678,365-station map, no supplied location, independent recordings can show the same place. Opening includes the time to the last selected frame from the recording start. Retro selects the widest arc anywhere in the clip. Times exclude file reading and precomputed ORB window selection. Partial observation evidence has no server truth.'))
if __name__=='__main__':run(sys.argv[1],sys.argv[2:])
