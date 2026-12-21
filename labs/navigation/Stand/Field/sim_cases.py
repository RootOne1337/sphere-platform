"""Independent, full-resolution test fixtures. The position and yaw never enter the locator."""
from Field.bundle import *
from Field.render import viewer,load_area,views,decode
import hashlib

def retained():
    cases=HOME/'temp/matrix'
    for folder in sorted(cases.iterdir()):
        if not (folder/'0.jpg').exists():continue
        views_=[(folder/(str(i)+'.jpg')).read_bytes() for i in range(8)]
        yield folder.name,[decode(b)for b in views_],dict(hashes=[hashlib.sha256(b).hexdigest()for b in views_])

def locate(bank,images):
    start=time.perf_counter()
    try:
        try:sweep=observe(images)
        except ValueError:
            setting=adjust(images,np.arange(len(images))*-math.tau/len(images))
            frames,az,pitch=canonical(images,*setting[:3])
            sweep=observe(frames,calibrated=(az,pitch))
        hits,perf=bank.locate(sweep.images,k=256,calibrated=(sweep.angles,sweep.pitch))
        rank=time.perf_counter()
        scene=new_scene(hits[0].eye)
        check=verify(scene,hits[0],sweep)
        return dict(hits=list(map(asdict,hits)),ranking=scale(rank-start),gpu=scale(perf['gpu']),
                    attempt=check,total=scale(time.perf_counter()-start))
    except ValueError as ex:return dict(error=str(ex),total=scale(time.perf_counter()-start))

def grade(row,truth):
    hits=row.get('hits',[]);attempt=row.get('attempt',{})
    e=truth['pos'];yaw=truth['yaw']
    logits=[(math.dist(h['eye'],e),abs(math.degrees(angle(h['heading']-yaw))))for h in hits]
    ranks=[j+1 for j,(d,y)in enumerate(logits) if d<5 and y<12]
    result=dict(id=row['id'],accepted=attempt.get('accepted',False),rank=ranks[0]if ranks else None,
                label=truth['mode'],error=row.get('error'),seconds=row['total'])
    if hits:
        result.update(top=scale(logits[0][0]),heading=scale(logits[0][1]),final=scale(math.dist(attempt['eye'],e)),
                deltaYaw=scale(abs(math.degrees(angle(attempt['heading']-yaw)))),
                score=scale(hits[0]['score']))
    return result

def repeat():
    b=Packed()
    rows=[]
    for name,imgs,data in retained():
        result=locate(b,imgs);rows.append(dict(**result,id=name,**data))
        print(name,result.get('total'),result.get('attempt',{}).get('accepted'),flush=True)
    write(RUNS/'retained.json',rows)
    truth={q['id']:q for q in read(RESULTS/'summary-evidence.json')['captures']}
    for row in rows:
        gt=truth[row['id']];assert row['hashes']==gt['hashes']
        print(grade(row,gt))
if __name__=='__main__':repeat()
