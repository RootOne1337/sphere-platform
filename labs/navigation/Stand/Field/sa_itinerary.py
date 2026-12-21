"""Small, source-checked evidence for travelled paths, including interrupted trips."""
from Field import *
from Field.sa_session import NATIVE


def sample(x,n):
    if len(x)<2:return np.round(x,2).tolist()
    d=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(x,axis=0),axis=1))]
    if d[-1]<.05:return [np.round(x[0],2).tolist()]
    ix=np.unique(np.clip(np.searchsorted(d,np.linspace(0,d[-1],n)),0,len(x)-1))
    return np.round(x[ix],2).tolist()


def measured(source,name,r,walk):
    if digest(source)!=r['trace']:raise ValueError('Unverified route '+name)
    t=read(source)
    raw=np.array([v for v in t['skeleton']if v[0]>=0])
    path=np.array(t['path'])[:,:2]
    targets=t['goals']if walk else r['requested']
    return dict(plan=sample(path,360),travel=sample(raw[:,2:4],480),
                goals=np.round(np.array(targets)[:,:2],2).tolist(),trace=r['trace'])


def evidence(name,title):
    r=read(RESULTS/f'summary-sa-{name}.json')
    walk=r['mode']=='walk'
    file=RUNS/f'{name}-itinerary.json'
    if file.exists():
        view=read(file)
        if view['trace']!=r['trace']:raise ValueError(name)
    else:
        view=measured(NATIVE/f'{name}.json',name,r,walk)
        write(file,view)
    data=dict(view,name=name,title=title,walk=walk,reason=r['reason'],arrived=r['arrived'],
              fix=r['timeToFix'],first=r['commandToMove'],duration=r['duration'])
    if walk:
        margin=r['floor']
        data.update(planned=r['plan']['length'],metres=r['travelMetres'],count=r['visited'],
                    finish=r['finalWorldDistance'],good=r['good'],samples=r['samples'],p95=r['trackError']['p95'],
                    strict=r['verifiedPavement'],right=margin['right']['metres']['other'],
                    allowed=margin['centre']['metres']['confirmed'],
                    blocked=[margin[k]['blocked']for k in ('left','centre','right')])
    else:
        bike=r['bike']
        last=r.get('departure',{})
        vision=bike['vision']
        data.update(planned=r['rideMetres'],metres=bike.get('travel',0.),count=len(r['visits'])+int(r['arrived']),
                    finish=last.get('finish'),approach=r['approach']['ground']['metres'],
                    tail=last.get('ground',{}).get('metres'),samples=vision['samples'],good=vision['valid'],
                    road=scale(sum(t.get('ground',{}).get('centre',{}).get('metres',{}).get('road',0)for t in (r['approach'],last))),
                    blank=(r.get('audit')or {}).get('centrePaint',{}).get('none'),
                    p95=vision.get('error',{}).get('p95'),restores=len(r.get('recoveries',[])))
    if data['count']>len(data['goals']):raise ValueError('More recorded visits than commands')
    return data


def summaries():
    choices=read(RESULTS/'summary-sa-series-auto-preview.json')['rows']
    batch=read(RESULTS/'summary-sa-series-walk-seven.json')['rows']
    index=[('delivery-northexit','Север · финиш'),('delivery-midnight','Ночь · потеря позиции'),
           ('delivery-steppe','4,33 км · финиш'),('walk-town','9 пеших целей'),('delivery-am','8 точек на скутере'),('delivery-closer','Пешком рядом'),
           ('delivery-neargo','Первый подход'),('delivery-fargo','Сдвиг на трассе'),
           ('delivery-horizon','Повтор трассы'),('delivery-northern','Ночная посадка'),
           ('delivery-northday','Дневной контроль')]
    return dict(rows=[evidence(k,t)for k,t in index if (RESULTS/f'summary-sa-{k}.json').is_file()],
                choices=[dict(mode=t['choice']['chosen'],metres=t['plan']['planned'],ready=t['ready'])for t in choices],
                planned=len(batch),within=sum(q['ready']is not None and q['ready']<=10 for q in batch))
