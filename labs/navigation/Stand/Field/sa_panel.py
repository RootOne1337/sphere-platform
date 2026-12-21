"""Link recorded inputs and held-out traces to the local viewer, without exporting game data."""
from Field import *
from Field.sa_session import NATIVE

def result(short):
    return read(RESULTS/f'summary-sa-{short}.json')

def chapters(label,video):
    tagged={'O14':('delivery-northexit',[(42.,'Поворот у перекрёстка'),(230.,'Связка трёх поворотов'),(509.,'Перед десятой точкой')]),
            'O13':('delivery-steppe',[(195.,'Поворот к третьей цели'),(282.,'Перекрёсток'),(705.,'Последние повороты')]),
            'O12':('delivery-am',[(69.,'Разворот по кварталу'),(101.,'Подъём'),(135.,'Обратный проезд')]),
            'O11':('delivery-al',[(71.,'Разворот по кварталу'),(101.,'Подъём'),(135.,'Обратный проезд')]),
            'O10':('delivery-aj',[(147.,'Подъём'),(269.,'Спуск с разметкой'),(450.,'Разворот')]),
            'O09':('delivery-af',[(262.,'Въезд на мост')]),
            'O08':('delivery-ad',[(190.,'Два поворота')]),
            'O07':('delivery-x',[(190.,'Два поворота')])}
    if label not in tagged:return {}
    trip,events=tagged[label]
    r=result(trip)
    if r['video']['sha256']!=video['original']:raise ValueError('Different source recording')
    offset=r['duration']-video['duration']
    if not 0<=offset<=4:raise ValueError('Unknown time offset')
    checkpoints=[dict(at=scale(s['second']-offset),metres=s['distance'])for s in r['visits']]
    data=NATIVE/(trip+'.json')
    card=RUNS/(trip+'-chapters.json')
    if data.exists():
        if digest(data)!=r['trace']:raise ValueError('Trip changed')
        log=read(data)
        if abs(log['foot'][0]['t']-offset)>.45:raise ValueError('Unexpected start of recording')
        events.extend([(log['mount']-offset-1.,'Посадка'),(log['dismount']-offset-1.6,'Высадка')])
        events.extend((q['t']-offset-1.5,'Повторный поиск')for q in log['rows']if 'recovered'in q)
        marks=[dict(at=round(t,1),label=name)for t,name in sorted(events)]
        if any(not 0<x['at']<video['duration']for x in marks+checkpoints):raise ValueError('Chapter outside video')
        write(card,dict(trace=r['trace'],video=video['sha256'],marks=marks))
    cached=read(card)
    if cached['trace']!=r['trace']or cached['video']!=video['sha256']:raise ValueError('Stale chapters')
    return dict(trip=trip,offset=scale(offset),chapters=cached['marks'],checkpoints=checkpoints)


def movies():
    clips=[
        ('O14','Северный район · 3,68 км','sa-north.webm',result('north-media'),
         'Позиция найдена за 5,70 с, движение началось через 6,99 с. Пешком 11,27 м, на скутере 3 680 м через 10 точек, после высадки 7,81 м пешком. Один повторный поиск. До цели 62 см. Первые секунды записи показывают начало движения.'),
        ('O13','4,33 км и десять точек','sa-highway.webm',result('highway-media'),
         'До скутера 12,28 м. На скутере 4 328 м, все 10 точек в пределах 19 см. Четыре остановки для проверки позиции. После высадки 8,41 м пешком. До цели 78 см. Позиция найдена за 7,93 с. Первый шаг через 10,05 с. Съёмка началась перед движением.'),
        ('O12','Возврат без остановок для поиска','sa-return-paced.webm',result('return-paced-media'),
         'Пешком до скутера, 2 504 м через 8 точек, высадка и ещё 7,7 м пешком. До первого нажатия 7,85 с. В этом заезде 10 быстрых смен направления камеры, в предыдущем 24. На 132 м осевая разметка не видна. Съёмка после поиска.'),
        ('O11','Обратный путь и восемь точек','sa-return.webm',result('return-media'),
         'Пешком к скутеру, разворот вокруг квартала, обратный проезд по той же улице и финиш пешком. На скутере пройдено 2 504 м. Две остановки для проверки позиции. До цели осталось 61 см. Запись после поиска.'),
        ('O10','Склоны и десять точек','sa-ridge.webm',result('ridge-media'),
         'Пешком к скутеру, 2 880 м по дороге, высадка и пеший финиш. До цели осталось 72 см. Скутер четырежды остановился для повторной проверки и поехал дальше. На спуске отрабатывает измерение высоты дороги. Съёмка началась после поиска.'),
        ('O09','Мост и десять точек','sa-bridge.webm',result('bridge-media'),
         'Пешком до скутера, 2 292 м по дороге и ещё 8 м пешком. На мосту скутер остановился для повторного поиска. Дальше доехал сам. До цели осталось 68 см. Съёмка началась после определения позиции.'),
        ('O08','Плавность на поворотах','sa-damped.webm',result('damped-media'),
         'На том же пути, что в O07, руль пять раз быстро сменил направление вместо прежних 25. Пройдены семь точек и пеший участок до финиша. До цели осталось 78 см.'),
        ('O07','Подъём и два поворота','sa-hill.webm',result('hill-media'),
         'Офлайн-движок · Поиск по всей карте за 7,20 с. Подход к скутеру, 1 375 м через семь точек и пеший финиш. До цели 61 см. Запись начинается после поиска. Связка поворотов на 03:10, высадка на 03:56.'),
        ('O06','Семь точек в тумане','sa-city-fog.webm',result('city-fog-media'),
         'Офлайн-движок · Первое лицо. Подход к скутеру, 1 210 м езды и пеший финиш. Три остановки для повторной привязки. Все семь точек пройдены, до цели 75 см. Старт из девяти мест. Туман задан на стенде.'),
        ('O05','По координатам через три точки','sa-delivery.webm',result('delivery-a')['video'],
         'Офлайн-движок · Первое лицо. Старт среди девяти мест, выбор стоянки у цели, 181 м на скутере и пеший финиш. До цели 63 см. Геометрия проезда проверялась по двум обследованным дорогам.'),
        ('O04','Левый поворот в городе','sa-city.webm',result('mix-i')['video'],
         'Офлайн-движок · Первое лицо. Старт из восьми мест, скутер, левый поворот, переход на правую полосу и пеший финиш. На выходе из поворота минимальный расчётный зазор до центра разметки составил 24 см.'),
        ('O03','Два пеших участка и скутер','sa-transfer.webm',result('mix-d')['video'],
         'Офлайн-движок · Первое лицо. Старт из восьми зон, посадка, 198 м по правой полосе, остановка и пеший финиш. На 13 м разметка не подтверждена. Оптика 114,5°. На краю кадра виден дефект неба.'),
        ('O01','Пешком к скутеру','sa-rider.webm',result('seat')['video'],
         'Офлайн-движок · Проверка посадки, разгона и торможения с заданной длительностью нажатий. Камера закреплена на голове. Самостоятельная езда по полосе здесь не проверялась.'),
        ('O02','Пешком с двумя поворотами','sa-walk-layers.webm',result('layered')['runs'][0]['capture'],
         'Офлайн-движок · Маршрут на 105 м с коррекцией по изображению. Съёмка до восстановления дальности у части зданий. В конце видна пятиэтажка с плоской крышей.')]
    out=[]
    for label,title,name,meta,text in clips:
        path=HOME/'reports'/name
        if path.resolve()!=path.absolute()or digest(path)!=meta['sha256']:raise ValueError(name)
        out.append(dict(label=label,title=title,detail=text,url=path.as_uri(),bytes=meta['bytes'],
             sha256=meta['sha256'],seconds=meta['duration'],source='lab-engine',**chapters(label,meta)))
    return out

def trajectory(r,name,title):
    p=NATIVE/f'{name}.json'
    reduced=RUNS/f'{name}-observed.json'
    if not p.exists():
        cache=read(reduced)
        if cache['summary']!=r:raise ValueError('Missing source or changed summary')
        return dict(cache['view'],title=title)
    if r.get('trace')and digest(p)!=r['trace']:raise ValueError('Input changed')
    record=read(p)
    g=np.array([v for v in record['skeleton']if v[0]>=0])
    rows=record['rows']
    t=g[:,0];pts=g[:,2:4]
    if t[-1]<1 or abs(r['duration']-t[-1])>1.3:raise ValueError('Invalid duration')
    distance=np.r_[0,np.cumsum(np.linalg.norm(np.diff(pts,axis=0),axis=1))]
    velocity=np.gradient(distance)/np.gradient(t).clip(.01)
    velocity=np.convolve(velocity,np.ones(9)/9,'same')
    numbers=np.array([i for i,v in enumerate(rows)if v['accepted']])
    stamps=np.array([rows[i]['t']for i in numbers]);pred=np.array([rows[i]['pose'][:2]for i in numbers])
    loc=np.column_stack([np.interp(stamps,t,axis)for axis in pts.T])
    error=np.linalg.norm(pred-loc,axis=1)
    times=[q['seconds']for q in r.get('goals',[])]
    if not times and 'requested'not in r and r['arrived']:times=[float(t[-1])]
    markers=np.minimum(len(t)-1,np.searchsorted(t,times))
    ix=np.unique(np.r_[markers,np.round(np.linspace(0,len(t)-1,min(len(t),840))).astype(int)])
    j=np.maximum(0,np.searchsorted(stamps,t[ix],side='right')-1)
    ok=(t[ix]-stamps[j]<.21)&(g[ix,12]>0)
    path=np.rint(np.c_[t[ix]*10,pts[ix]*10,distance[ix]*10,velocity[ix]*100,np.degrees(g[ix,9]),
                       error[j]*1000,ok,numbers[j]+1]).astype(int)
    view=dict(name=name,title=title,kind='engine',metres=r['travelMetres'],duration=r['duration'],
                first=r['firstImageSeconds'],plan=r.get('plan',{}).get('time'),status='arrived'if r['arrived']else 'stopped',
                preset={1:'day',4:'twilight',8:'night',9:'fog'}.get(r['light'][1],'mobile-slot'),preload=r['indexSeconds'],
                sceneLoad=None,expected=r.get('requested',1),matched=r['good'],images=r['samples'],p95=r['trackError']['p95'],
                maximum=r['trackError']['max'],rate=round(r['samples']/r['duration'],1),holds=max(0,r['starts']-1),
                worstStop=max([q['error']for q in r.get('goals',[])]or[r['goalDistance']])if len(times)else None,
                stops=np.searchsorted(ix,markers).tolist(),path=path.tolist(),health=r.get('health'),
                mode=r.get('start',{}).get('mode','world'if r.get('plan')else 'route'),planned=r['routeMetres'],ready=r.get('firstKey'))

    write(reduced,dict(source=digest(p),summary=r,view=view))
    return view

def delivery_view(name,title):
    p=NATIVE/f'{name}.json'
    reduced=RUNS/f'{name}-observed.json'
    r=result(name)
    if not p.exists():
        cache=read(reduced)
        if cache['summary']!=r:raise ValueError('Missing source or changed delivery')
        return dict(cache['view'],title=title)
    if digest(p)!=r['trace']:raise ValueError('Delivery journal changed')
    record=read(p)
    g=np.array([v for v in record['skeleton']if v[0]>=0])
    t=g[:,0];pts=g[:,2:4]
    mode=np.select([t<record['mount'],t<record['transition'],t<record.get('dismount',math.inf),t<record.get('depart',math.inf)],[0,1,2,3],default=4)
    d=np.r_[0.,np.linalg.norm(np.diff(pts,axis=0),axis=1)]
    d[(mode==1)|(mode==3)]=0.
    distance=np.cumsum(d)
    from scipy.ndimage import gaussian_filter1d
    velocity=gaussian_filter1d(d,3.)/np.maximum(.001,gaussian_filter1d(np.gradient(t),3.))
    velocity[(mode==1)|(mode==3)]=0.
    rows=record['foot']+record['rows']+record['tail']
    stamps=np.array([row['t']for row in rows]);passed=np.array([row['accepted']for row in rows])
    pos=np.array([row.get('eye',row.get('pose'))[:2]for row in rows])
    actual=np.column_stack([np.interp(stamps,t,axis)for axis in g[:,2:4].T])
    mask=np.array(['eye'in row for row in rows])
    actual[mask]=np.column_stack([np.interp(stamps[mask],t,axis)for axis in g[:,13:15].T])
    error=np.linalg.norm(pos-actual,axis=1)
    times=[q['second']for q in r['visits']]
    if r['arrived']:times.append(t[-1])
    markers=np.minimum(len(t)-1,np.searchsorted(t,times))
    ix=np.unique(np.r_[markers,np.round(np.linspace(0,len(t)-1,min(len(t),1120))).astype(int)])
    j=np.maximum(0,np.searchsorted(stamps,t[ix],side='right')-1)
    ok=passed[j]&(t[ix]-stamps[j]<.21)&(stamps[j]<=t[ix])&(g[ix,12]>0)&(mode[ix]%2==0)
    path=np.rint(np.c_[t[ix]*10,pts[ix]*10,distance[ix]*10,velocity[ix]*100,np.degrees(g[ix,9]),
                       error[j]*1000,ok,j+1,mode[ix]]).astype(int)
    a=r['setup'];seed=r['seed'];bike=r['bike']
    tail=r.get('departure')or {}
    met=r['approach']['ground']['metres']+bike['travel']+tail.get('ground',{}).get('metres',0.)
    gaps=record['transition']-record['mount']
    if 'depart'in record:gaps+=record['depart']-record['dismount']
    audit=r.get('audit')or result('axis-'+name)
    if audit['trace']!=r['trace']:raise ValueError('Different paint audit')
    view=dict(name=name,title=title,kind='engine',transfer=True,network=record['label']=='network',metres=scale(met),duration=r['duration'],
              first=r['timeToFix'],plan=max(0.,seed['prepared']-r['timeToFix']),status='arrived'if r['arrived']else 'stopped',
              overlap=audit['centrePaint']['overlap'],relocks=len(r.get('recoveries',[])),reason=r['reason'],
              graphCross=audit['graph']['bodyOverlap'],graphMin=audit['graph']['body']['min'],
              footRoad=sum(((phase.get('ground')or {}).get('centre',{}).get('metres',{}).get('road',0.))
                           for phase in (r['approach'],tail)),
              preset={1:'day',4:'twilight',8:'night',9:'fog'}.get(r['conditions'][0][4],'mobile-slot'),preload=seed['load'],
              sceneLoad=a['window'].get('prepare'),expected=len(r['requested']),matched=int(passed.sum()),images=len(rows),
              p95=scale(np.quantile(error[passed],.95)),maximum=scale(error[passed].max()),
              rate=round(len(rows)/max(.1,r['duration']-(gaps)),1),
              worstStop=max([u['distance']for u in r['visits']]+([tail['finish']]if 'finish'in tail else []),default=None),stops=np.searchsorted(ix,markers).tolist(),
              path=path.tolist(),health=[r['health'],r['health']],mode=r['mode'],planned=a['approach']+bike['planned']+a['departure'],
              ready=r['commandToMove'],places=seed['places'],drive=bike['travel'],unmarked=audit['centrePaint']['none'],
              target=tail.get('finish'),remaining=scale(xy(pts[-1],r['requested'][-1])),side=bike['crossTrack']['p95'])
    write(reduced,dict(source=r['trace'],summary=r,view=view))
    return view

def panel():
    examples=[('journey-i','Девять целей · вечер и ночь'),('journey-f','Пять целей · туман'),('journey-e','Туман · остановка на мосту'),
              ('journey-h','Без каталога · закат'),('journey-d','До исправления · город'),
              ('journey-c','До исправления · за городом')]
    runs=[trajectory(result(n),n,title)for n,title in examples if (RESULTS/f'summary-sa-{n}.json').exists()]
    mixed=[('delivery-northexit','Север · 10 точек и пеший финиш'),
           ('delivery-steppe','4,33 км · десять точек и пеший финиш'),
           ('delivery-northday','3,68 км · высадка без пешего финиша'),
           ('delivery-am','Плавный возврат · 8 точек и пеший финиш'),
           ('delivery-al','Возврат · 8 точек и пеший финиш'),
           ('delivery-ak','Подъём · потеря позиции на 553 м'),
           ('delivery-aj','Склоны · 10 точек и пеший финиш'),
           ('delivery-af','Мост · 10 точек и пеший финиш'),
           ('delivery-ad','Плавность · 7 точек и пеший финиш'),
           ('delivery-ah','Подъём · потеря позиции на 819 м'),
           ('delivery-ag','Спуск · потеря позиции на 1 630 м'),
           ('delivery-ac','Мост · остановка на 1 574 м'),
           ('delivery-ab','Утренняя поездка · 6 точек и пеший финиш'),
           ('delivery-aa','Спуск · 10 точек и пеший финиш'),
           ('delivery-z','Остановка на спуске · 9 из 10 точек'),
           ('delivery-y','Выезд за осевую · 10 точек без финиша'),
           ('delivery-x','Повтор с записью · 7 точек и финиш'),
           ('delivery-w','Подъём и два поворота · 7 точек и финиш'),
           ('delivery-v','Выезд за осевую · 6 из 7 точек'),('delivery-u','Остановка на подъёме · 6 из 7 точек'),
           ('delivery-o','По всей карте · город · 7 точек и финиш'),('delivery-p','По всей карте · запад · 5 точек и финиш'),
           ('delivery-l','Туман · 7 точек и пеший финиш'),('delivery-i','Город · 7 точек и пеший финиш'),('delivery-c','Запад · 5 точек и пеший финиш'),('delivery-a','Город · 3 точки и пеший финиш')]
    runs=[delivery_view(n,title)for n,title in mixed]+runs
    for r,time_ in zip(result('layered')['runs'],('день','туман','ночь')):
        runs.append(trajectory(r,r['id'],f'Два поворота · {time_}'))
    for item in runs:
        file=RESULTS/f"summary-sa-floor-{item['name']}.json"
        if file.exists():item['floor']=read(file)['centre']['metres']
    metrics=dict(globalSearch=result('global'),known=result('global-place-v4'),heldOut=result('places-negative-v4'),
        optics=result('lens'),drive=result('active-e'),
        geometry=result('placements'),building=result('roof'),health=result('health'))
    metrics['offset']=dict(plan=result('offset-a')['plan'],world=result('global-offset-world1'),known=result('global-offset-known1'))
    metrics['offset']['dual']=result('global-offset-dual2')
    metrics['cross']=result('compare-calib1')['profiles']
    for item in metrics['cross']:
        meta=item['meta']
        if digest(HOME/'reports'/(meta['tag']+'.png'))!=meta['sha256']:raise ValueError(meta['tag'])
    metrics['opening']={}
    for tag in ['first','second','third','settle-b']:
        r=result('opening-'+tag)
        if r['count']!=len(r['observations'])or r['permitMotion']:raise ValueError('Unexpected opening report')
        if any(row['source']!=read(RUNS/f"archive-{row['index']:02}.json")['sha256']for row in r['observations']):
            raise ValueError('Unknown Android input')
        metrics['opening'][tag]=r
    metrics['districts']=districts()
    studies=[('mt-pair-1','1 · Исходный поиск','Первая съёмка в 24 местах',False),
             ('fast-dev-c','1 · Повтор','Те же кадры после изменения порядка поиска',True),
             ('real96-a','2 · Исходный поиск','Второй набор мест до проверки силуэтов',False),
             ('adapt-old-a','2 · С калибровкой','Те же кадры с поправкой материалов, калибровкой и проверкой обочины',True),
             ('adapt-new-a','3 · Новые места','Первая проверка в незнакомых местах',False),
             ('lean-new-a','3 · Один индекс','После разбора ошибок на тех же кадрах. Основные буферы на видеокарте занимают 7,14 ГБ',True),
             ('single-range-a','4 · На дороге','Новые места. Добавлены старты на дорогах. Четыре сочетания времени и погоды',False),
             ('visible-range-a','4 · Повтор','Те же снимки дороги с новым учётом освещения и направления границ',True),
             ('single-factor-a','5 · Свет и туман','В новых местах проверены два времени суток с туманом и без него',False),
             ('visible-factor-a','5 · Повтор','На тех же кадрах проверяем влияние новой обработки видимости',True),
             ('single-season-a','6 · Другие условия','Ещё 24 места с четырьмя новыми сочетаниями времени и погоды',False),
             ('visible-season-a','6 · Повтор','Новая обработка тех же снимков. Повторные съёмки исключены из числа удачных стартов',True)]
    metrics['paired']=[]
    for version,title,subtitle,known in studies:
        if not (RESULTS/f'summary-sa-paired-{version}.json').exists():continue
        values=paired(version,replay=version=='fast-dev-c')
        metrics['paired'].append(dict(values,title=title,subtitle=subtitle,known=known))
    metrics['follow']=following()
    metrics['streets']=streets()
    metrics['commands']=command_series()
    from Field.sa_itinerary import summaries
    metrics['itineraries']=summaries()
    return runs,metrics

def districts():
    runs=[]
    for number,tag,title,explanation in [
        ('01','sites-first','Исходный поиск','Первые 24 места, исходный алгоритм.'),
        ('01','native-c','После настройки','Повтор первых 24 обзоров, использованных при разработке.'),
        ('02','native-hold1','Новые места','Первые ответы на 24 новых обзорах, отложенных до окончания настройки.')]:
        plan=result('districts-'+number)['plan']
        batch=result('districts-'+number+'-packets')
        if batch['plan']!=digest(RESULTS/f'summary-sa-districts-{number}.json'):raise ValueError('Survey source')
        if read(RESULTS/f'summary-registered-{tag}.json')['packets']!=digest(RESULTS/f'summary-sa-districts-{number}-packets.json'):
            raise ValueError('Different survey packets')
        trial=result('global-'+tag)
        verdict=result('survey-'+tag)
        notes=read(RESULTS/f'summary-diagnosis-{tag}.json')['rows']
        if not (len(trial['trials'])==len(notes)==len(plan)==24):raise ValueError('Survey size')
        rows=[]
        for job,photo,measured,explained in zip(plan,batch['packets'],trial['trials'],notes):
            key=job['id']
            if not key==photo['id']==measured['id']==explained['id']:raise ValueError('Survey order')
            source=NATIVE/(key+'-ring.npz')
            if digest(source)!=photo['sha256']:raise ValueError('Image changed')
            # Keep only three raw, unmodified camera samples per case for the interactive viewer.
            with np.load(source,allow_pickle=False)as data:
                indices=np.rint(np.arange(3)*(len(data.files)-1)/3).astype(int)
                frames=[]
                for j in indices:
                    path=RUNS/f'{key}-sensor-{j}.jpg'
                    blob=data[f'v{j}'].tobytes()
                    if not path.exists():
                        with path.open('xb')as io:io.write(blob)
                    if path.is_symlink()or path.read_bytes()!=blob:raise ValueError('Frame changed')
                    frames.append('../results/field/'+path.name)
            rows.append(dict(id=key,frames=frames,light=job['light'],nearby=job['nearby'],district=job['density'],
                start=np.round(job['start'],2).tolist(),result=measured,issue=explained['case'],
                drift=explained['driftZ'],first=explained['firstCapture']))
        runs.append(dict(id=tag,rows=rows,verdict=verdict,title=title,explanation=explanation))
    return runs

def paired(version,replay=False):
    packet=result('paired-'+version)
    original='mt-pair-1'if replay else version
    registry=RESULTS/f'summary-registered-{original}.json'
    if replay and packet['source']!=digest(RESULTS/f'summary-sa-global-{version}.json'):raise ValueError('Different replay inputs')
    if result('paired-'+original)['registration']!=digest(registry):raise ValueError('Different crossover registration')
    blobs={}
    for group in read(registry)['blocks']:
        path=RESULTS/group['source']
        if path.name!=group['source']or digest(path)!=group['digest']:raise ValueError('Crossover source mismatch')
        blobs.update({q['id']:q['sha256']for q in read(path)['packets']})
    shots={q['id']:q for q in result('global-'+version)['trials']}
    if set(shots)!=set(blobs)or len(shots)!=96:raise ValueError('Missing crossover images')
    data=[]
    for group in packet['siteResults']:
        views=[]
        for key in group['ids']:
            r=shots[key]
            source=NATIVE/f'{key}-ring.npz'
            if r['packet']!=blobs[key]or digest(source)!=blobs[key]:raise ValueError('Changed first view')
            with np.load(source,allow_pickle=False)as f:
                raw=f['v0'].tobytes()
            ext='.jpg'if raw.startswith(b'\xff\xd8')else '.png'if raw.startswith(b'\x89PNG')else None
            if not ext:raise ValueError('Unrecognised sensor format')
            target=RUNS/(key+'-forward'+ext)
            if not target.exists():
                with target.open('xb') as f:f.write(raw)
            if target.is_symlink()or target.read_bytes()!=raw:raise ValueError('Different forward image')
            views.append(dict(image='../results/field/'+target.name,fail=key in packet['acquisitionFailures'],packet=blobs[key],
                **{k:r.get(k)for k in ('id','onTime','accepted','accurate','combined','scan','processing','error','degrees')}))
        if sum(int(q['onTime']and not q['fail']) for q in views)!=group['completed']:raise ValueError('Different paired counts')
        data.append(dict(id=group['site'],count=group['completed'],views=views))
    return dict(sites=data,exposures=packet['exposures'],first=packet['first'],always=packet['always'],never=packet['never'],
                startup=packet.get('startup'),version=version,replay=replay)

def command_series():
    doc=result('series-coverage-first')
    requests=read(HOME/'missions/coverage-v1.json')
    if not doc['complete'] or doc['drive']or doc['requests']!=requests or doc['map']!=REV:
        raise ValueError('Different command set or incomplete series')
    rows=[]
    for req,row in zip(requests,doc['rows'],strict=True):
        item={k:row[k]for k in ('site','name','hour','weather')}
        if any(req[k]!=v for k,v in item.items())or row['arrived']:raise ValueError('Unexpected command result')
        if row['planned']:
            q=row['plan']
            if not (0<q['seed']['scan']<=row['fix']<=row['ready']<=row['wall'] and
                row['fix']==q['seed']['fromFirstFrame'] and len(q['requested'])==q['stops']+1):
                raise ValueError('Invalid event times or missing stops')
            z=q['safety']
            item.update(fix=row['fix'],ready=row['ready'],error=row['error'],scan=q['seed']['scan'],
                approach=q['approach'],depart=q['departure'],metres=q['planned'],stops=q['stops'],
                turns=z['turns'],unknown=z['unknown'],goal=q['requested'][-1])
        elif row['reason']!='Unconfirmed starting location':
            raise ValueError('Unknown rejection class')
        rows.append(item)
    return dict(setup=doc['setup'],rows=rows)

def streets():
    kernel=result('kerbs')
    out=[]
    for version in ('beta','gamma','delta','epsilon','zeta','theta'):
        doc=result('streets-'+version)
        if doc['source']!=digest(RESULTS/'summary-sa-kerbs.json'):raise ValueError('Different kerb list')
        if len(doc['cases'])!=len(kernel['plan'])or len(doc['cases'])!=48:raise ValueError('Missing street pair')
        for i,(r,p)in enumerate(zip(doc['cases'],kernel['plan'])):
            if r['plan']!=p or r['index']!=i or (r['checked']and not r['connected']):raise ValueError('Different command')
            if r['connected']:
                blocked=any(r['road'][k] for k in ('graphOverlap','axisOverlap','unsupported','outerCross','missingOuter'))
                if blocked==r['checked']:raise ValueError('Different footprint')
        if sum(x['checked']for x in doc['cases'])!=doc['checked']:raise ValueError('Different plan count')
        out.append(doc)
    return out

def following():
    from Field.archive import captures
    sources=captures()
    matrices=[]
    for label,title in [('initial','По соседним кадрам'),('compass','С повторным поиском направления'),
                        ('guard-a','С проверкой объектива и крена')]:
        report=RESULTS/f'summary-sa-android-follow-{label}.json'
        if not report.exists():continue
        info=read(report)
        if info['permitMotion'] or info['seconds']!=54:raise ValueError('Different video test')
        videos=[]
        for item in info['clips']:
            i=item['index']
            p=CACHE/f'follow-{label}-{i:02d}.json'
            if digest(p)!=item['trace']:raise ValueError('Different follow-up trace')
            if not matrices and digest(sources[i])!=item['seed']['source']:raise ValueError('Mobile video changed')
            rows=[r for r in read(p) if r['public']]
            timeline=[[r['t'],int(bool(r['pose'])),int(bool(r.get('relock'))),r['frame'],int(bool(r.get('blocked')))] for r in rows]
            if sum(v[4]for v in timeline)!=item['stats'].get('blocked',0)or any(v[1]and v[4]for v in timeline):
                raise ValueError('Unsafe tracking presentation')
            stats_=item['stats']
            if sum(v[1] for v in timeline)!=stats_['verified'] or len(rows)!=stats_['total']:
                raise ValueError('Follow-up count changed')
            if any(r[0]<item['seed']['ready'] or (k and timeline[k-1][0]>=r[0]) for k,r in enumerate(timeline)):
                raise ValueError('Invalid follow-up times')
            videos.append(dict(id=i,source=item['seed']['source'],url=sources[i].as_uri(),
                start=item['seed']['ready'],points=timeline,stats=stats_))
        if matrices:
            order=[q['id']for q in matrices[0]['clips']]
            videos.sort(key=lambda q:order.index(q['id']))
            for a,b in zip(matrices[0]['clips'],videos,strict=True):
                if a['id']!=b['id'] or a['start']!=b['start'] or a['source']!=b['source'] or [
                        (q[0],q[3])for q in a['points']]!=[(q[0],q[3])for q in b['points']]:
                    raise ValueError('Unpaired follow-up samples')
        matrices.append(dict(label=label,title=title,clips=videos))
    return matrices
