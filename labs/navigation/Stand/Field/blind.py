"""Blind inference first. Read independent evaluation labels only after saving predictions."""
from Field.rings import *
import argparse
from dataclasses import asdict

def locate_queries(root,mode=0,limit=0,engine=Bank,tag='rings',k=256):
    b=engine(mode)
    rows=[]
    for q in read(root/'queries.json'):
        if mode and q['mode']!=mode:continue
        row=dict(id=q['id'])
        try:
            t=time.perf_counter()
            imgs=read_frames([root/p['path']for p in q['frames']])
            hits,perf=b.locate(imgs,k=k)
            row.update(perf=perf,seconds=scale(time.perf_counter()-t),hits=list(map(asdict,hits)))
        except ValueError as exc:
            row.update(error=str(exc),hits=[])
        print(q['id'],row.get('seconds'),str(row.get('hits')[:1])[:130],row.get('error',''),flush=True)
        rows.append(row)
        if limit and len(rows)>=limit:break
    path=RUNS/(tag+'.json')
    write(path,dict(name=tag,init=scale(b.init),points=b.count,bytes=b.bytes,device=b.device,queries=rows))
    return path

def analyse(root,path):
    trial=read(path); truth={q['id']:q for q in read(root/'truth.json')['cases']}
    rows=[]
    for r in trial['queries']:
        q=truth[r['id']];hits=r['hits']
        distances=[math.dist(q['eye'],h['eye'])for h in hits]
        rotation=[abs(math.degrees(angle(h['heading']-q['yaw']))) for h in hits]
        ranks=[j+1 for j,(d,y)in enumerate(zip(distances,rotation)) if d<5 and y<12]
        v=dict(id=q['id'],outdoor=q['outdoor'],weather=q['weather'],mode=q['mode'],rank=ranks[0]if ranks else None,error=r.get('error'))
        if hits:
            v.update(best=scale(min(distances)),first=scale(distances[0]),yaw=scale(rotation[0]),top=scale(hits[0]['score']),seconds=r['seconds'])
        print(v['id'],v['rank'],v.get('first'),v.get('yaw'),v.get('best'),q['weather'])
        rows.append(v)
    print('Recall@k',[(k,sum((v['rank']or 100000)<=k for v in rows))for k in (1,5,20,64,256)],'time',stats([v['seconds']for v in rows if 'seconds'in v]))
    write(RUNS/(trial['name']+'-score.json'),dict(rows=rows,sha256=digest(path)))
    return rows

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--mode',type=int,default=0);p.add_argument('--limit',type=int,default=0)
    p.add_argument('--tag',default='rings');p.add_argument('--root',default='.')
    args=p.parse_args()
    root=WORLD/args.root
    path=locate_queries(root,args.mode,args.limit,tag=args.tag)
    analyse(root,path)
