"""One-to-one replays with the last completed observation from the corresponding camera stream."""
from Field.film import *
CUTS={
 'turnback':('visual-city-day','day','АРЗАМАС','Разворот',252,541,14),
 'lanes':('lane-outer-city-fog','fog','ГОРОД','Перестроение',256,27.5,18),
 'sight':('visual-city-day','day','АРЗАМАС','По зрению',92,58,12),
 'country':('visual-lake-night','night','ОЗЕРО','По зрению',100,36,10),
 'drive':('climb-dock-0-day','day','НИЖНИЙ','По зрению',117,243,12)
}
def replay(label):
    tag,weather,area,action,cover,t,dur=CUTS[label]
    job=read(RUNS/(tag+'.json'))
    planted=label in ('turnback','crossing','bypass')
    frames,meta=clip(tag,t,dur,settle=planted)
    if planted:meta['gait']='stance-2'
    p=RUNS/(tag+'-observations.npz')
    events=np.load(p)['events']
    if job.get('widthFromAxis')=='variable':
        from Field.axis_audit import Axis
        from Field.arc import Arc
        route=read(RUNS/(job['route']+'.json'))
        trace=np.load(RUNS/(tag+'.npz'))['pose']
        positions=trace[[int(round(a['time']*30))for a in frames]]
        side,station=Axis(Arc(job['road'])).audit(positions[:,1:3])
        for row,d,s,r in zip(frames,side,station,positions):
            change=next((x for x in route['sections']if x['begin']<=s<x['full']or x['last']<s<=x['end']),None)
            if change:phase='Перестроение вправо'if s<change['full']else'Перестроение влево'
            elif abs(r[6])>.2:phase='Поворот налево'if r[6]>0 else'Поворот направо'
            elif any(x['full']<=s<=x['last']for x in route['sections']):phase='Крайняя правая полоса'
            elif any(x['end']<s<x['hi']for x in route['sections']):phase='Подготовка к повороту'
            else:phase='Движение по дороге'
            row['stripe']=dict(label=phase,offset=float(d),lean=float(abs(math.degrees(r[11]))))
    if not np.all(events[1:,0]>events[:-1,0])or len(events)!=job['observationFrames']:raise ValueError('Observation count')
    for row in frames:
        j=int(np.searchsorted(events[:,0],row['time'],side='right'))-1
        if j<0:raise ValueError('No observation')
        r=events[j]
        row['fix']=dict(ok=bool(r[1]),hz=job['rate'],n=int(r[2]),error=float(100*r[6]),
                        age=min(1.,float((row['time']-r[0])*job['rate'])+.1),id=j+1)
    meta.update(observations=digest(p),first=frames[0]['fix']['id'],last=frames[-1]['fix']['id'])
    print(meta,flush=True)
    write(CACHE/(tag+'-frames.json'),dict(frames=frames,meta=meta))
    WORK[label]=(tag,weather,area,action,cover)
    render(label)
if __name__=='__main__':
    for label in sys.argv[1:]or ['sight']:replay(label)
