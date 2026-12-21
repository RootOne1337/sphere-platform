"""Falsification deck. Preserve false hypotheses, even those eliminated in previous versions."""
from Field.validation import data,calibrate,labels
from Field.silhouette import alternate
from Field.projected_search import partial_scene
from Field.context import agreement
from Field import *

def deck():
    cases=[('unseen','g6',['U027','U036','U037']),('departures','g2',['D002']),
           ('departures','g6',['D002']),('classic','g2',['W31','W32']),('classic','g6',['W32','W33','W36']),
           ('blind-v2','g6',['W21']),('holdout-v3','g6',['W23'])]
    out=[]
    for tag,v,ids in cases:
        truth=labels(tag)
        records={r['id']:r['record']for r in read(RUNS/f'{v}-{tag}.json')}
        for name,frames in data(tag):
            if name not in ids:continue
            log=records[name]
            best=max(log.get('attempts',[]),key=lambda a:(a.get('context',{}).get('total')or 0))
            trial=best['test'];sweep=calibrate(frames,tag);scene=partial_scene(trial['eye'])
            context=agreement(scene,trial,sweep)
            verified=alternate(scene,trial,context,sweep)
            del scene
            q=truth[name]
            d=scale(math.dist(trial['eye'],q['pos']))
            a=scale(math.degrees(abs(angle(trial['heading']-q['yaw']))))
            row=dict(tag=tag,version=v,id=name,distance=d,degrees=a,allowed=verified,context=context)
            out.append(row)
            print(tag,v,name,d,verified,context.get('basis','-'),flush=True)
            if verified and (d>.5 or a>3.):raise RuntimeError('False candidate admitted')
    save('shadow',dict(purpose='Ablation of alternative evidence only. Selected hard cases, not an accuracy estimate.',samples=out))
if __name__=='__main__':deck()
