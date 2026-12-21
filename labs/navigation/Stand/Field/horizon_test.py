"""Candidate availability tests. This is diagnostic only and never authorizes a position."""
from Field.validation import *
from Field import horizon
from Field.check_horizon import verify as numerical

def hits(bank,tag,limit=None):
    rows=[]
    for name,batch in data(tag):
        if limit and name not in limit:continue
        row=dict(id=name)
        try:
            t=time.perf_counter()
            sensor=calibrate(batch,tag)
            calibrated=time.perf_counter()
            heads=horizon.pool(bank,sensor)
            row.update(ranking={k:[asdict(h)for h in v]for k,v in heads.items()},
                      relative=scale(calibrated-t),seconds=scale(time.perf_counter()-calibrated))
        except ValueError as ex:row.update(error=str(ex),ranking={})
        rows.append(row)
        print(name,row.get('seconds'),row.get('error',''),flush=True)
    write(RUNS/f'az192-{tag}.json',rows)
    if tag!='real':grade(tag,rows)
    return rows

def grade(tag,rows):
    truth=labels(tag);score=[]
    for row in rows:
        wanted=truth[row['id']]
        ranks={}
        for key,hits in row['ranking'].items():
            options=[(j+1,math.dist(h['eye'],wanted['pos']),abs(math.degrees(angle(h['heading']-wanted['yaw']))))
                     for j,h in enumerate(hits)]
            ranks[key]=next((j for j,d,r in options if d<5 and r<12),0)
        score.append(dict(id=row['id'],ranks=ranks,best=min((v for v in ranks.values()if v),default=0)))
    write(RUNS/f'az192-{tag}-score.json',score)
    print(tag,len(rows),'best possible in first 1/3/8/32/64',
          [sum(0<q['best']<=size for q in score)for size in [1,3,8,32,64]],
          'absent',[q['id']for q in score if not q['best']],flush=True)
    return score

if __name__=='__main__':
    b=horizon.Horizon()
    numerical(b)
    for tag in sys.argv[1:]or ['departures','survey','real','classic','blind-v2','holdout-v3','retained']:hits(b,tag)
