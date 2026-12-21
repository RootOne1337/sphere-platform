"""One local, script-free build step. The output has no network dependencies.
A compact trajectory is for display. Audit figures always use complete 30 Hz traces.
"""
from Field.evidence import one,WALK,RIDE
from Field.archive import CLIPS
from Field.roads import read_vehicle_paths
from Field.scorecard import success
from Field import *
import base64,zlib
from Field.sa_panel import movies,panel as physical_panel

FRESH=['live-block-1-10-day','live-block-14-4-night','live-block-22-3-day','live-block-2-6-fog','live-block-18-10-mobile-slot','live-block-4-5-mobile-slot']
EXTRA=['lane-outer-city-fog','depth-outer-long-day','proof-dock-1-fog']
ORIGINALS=[
 (5,'live-walk-now-053045','walk-batyrevo-live-053712.webm','Батырево · первый выход',
  'Цель в 68 м. В журнале подтверждено смещение на 2,32 м. Затем навигатор теряет положение. Дальше в кадре долго нет движения.'),
 (19,'production-clinic-walk-065451','clinic-walk-065503.webm','У клиники · поиск позиции',
  'В начале виден поворот у здания. В журнале попытка заканчивается закрытием канала управления. Прибытие не подтверждено.'),
 (6,'live-walk-now-053045','walk-batyrevo-patched-054134.webm','Батырево · повторный поиск',
  'Повтор с восстановлением позиции. В журнале нет подтверждённого прохода до цели.'),
 (4,'live-walk-now-053045','walk-batyrevo-high-detail-054335.webm','Батырево · детализация',
  'Проверка тротуаров завершилась ошибкой запроса. Для сравнения сохранены исходные кадры.')]
def originals():
    files=[]
    for i,folder,name,title,detail in ORIGINALS:
        path=CLIPS/folder/name
        row=read(RUNS/f'archive-{i:02}.json')
        if path.resolve()!=path.absolute() or digest(path)!=row['sha256']:
            raise ValueError(f'Unrecognised capture {name}')
        files.append(dict(label=row['id'],title=title,detail=detail,url=path.as_uri(),bytes=path.stat().st_size,
                          sha256=row['sha256'],seconds=round(row['duration'],1),source='live-android-webm'))
    return files

TITLES={
 'live-block-18-10-mobile-slot':'Десять целей в квартале','live-block-4-5-mobile-slot':'Пять целей у дороги',
 'live-block-2-6-fog':'Обход в тумане',
 'live-block-1-10-day':'Жилой квартал','live-block-14-4-night':'Западный район','live-block-22-3-day':'Открытая тропа',
 'lane-outer-city-fog':'Перестроение в тумане','depth-outer-long-day':'Крайняя правая полоса',
 'proof-dock-1-fog':'Та же дорога по старой линии','visual-city-day':'Квартал с возвратом','visual-city-mixed':'Квартал с пропусками',
 'visual-steppe-fog':'Степь в тумане','visual-steppe-mixed':'Степь с пропусками','visual-lake-night':'Тропа у озера',
 'climb-dock-0-day':'Подъём и спуск','climb-dock-3-mobile-slot':'Городская дорога',
 'climb-dock-4-night':'Ночной поворот','climb-dock-5-day':'Дневной проезд','climb-dock-6-fog':'Дорога в тумане'}
def dossier():
    summaries=[]
    for name in FRESH+EXTRA+WALK+RIDE:
        row=one(name);doc=read(RUNS/(name+'.json'))
        if 'livePlan'in doc:
            p=doc['livePlan'];row.update(planner=p['seconds'],coldToPlan=scale(p['seconds']+row['cold']['total']))
        row.update(atlasArrival=doc.get('detector',{}).get('accepted'),title=TITLES[name])
        summaries.append(row)
    videos=movies()+originals()
    live=[x for x in summaries if x.get('planner')is not None]
    d=dict(revision=REV,version='0.19.1',runs=summaries,media=videos,missions=dict(
        ids=[a['id']for a in live],distance=scale(sum(s['metres']for s in live)),rays=sum(s['footing']['rays']for s in live),
        steps=sum(s['tickCount']for s in live),observations=sum(s['images']for s in live),matched=sum(s['matched']for s in live),
        stops=sum(s['visited']for s in live),planned=sum(s['stops']for s in live),
        ready=stats([s['coldToPlan']for s in live])))
    save('field',d)
    return d

def track(item):
    name=item['id'];p=RUNS/(name+'.npz');src=read(p.with_suffix('.json'))
    data=np.load(p)['pose']
    a=np.load(RUNS/(name+'-observations.npz'))['events']
    samples=np.linspace(0,len(data)-1,min(len(data),680)).astype(int)
    # Pin all actual stops as separate samples.
    stops=np.array([round(k[1]*30)for k in src['visits']],dtype=int)
    samples=np.unique(np.r_[samples,stops])
    k=np.clip(np.searchsorted(a[:,0],data[samples,0]+.00001,side='right')-1,0,len(a)-1)
    sub=data[samples]
    path=np.c_[np.rint(sub[:,0]*10),np.rint(sub[:,1:3]*10),np.rint(sub[:,7]*10),
               np.rint(sub[:,5]*100),np.rint(np.degrees(sub[:,4])),np.rint(a[k,6]*1000),a[k,1],k+1].astype(int)
    return dict(name=name,title=item['title'],kind=item['kind'],metres=item['metres'],duration=item['duration'],
                first=item['cold']['total'],plan=item.get('planner'),status=item['result'],preset=item['preset'],
                preload=item['cold']['index'],sceneLoad=item['firstLoad'],expected=item['stops'],
                missing=(item.get('material')or{}).get('missing',0),
                untyped=(item.get('material')or{}).get('untyped',0),
                matched=item['matched'],images=item['images'],p95=item['errXY']['p95'],maximum=item['errXY']['max'],
                maxSpeed=item['maxSpeed'],rate=item['feedbackHz'],holds=item['holds'],worstStop=item['stopError'],
                stops=np.searchsorted(samples,stops).tolist(),path=path.tolist())
def map_data():
    vertices,edges,_=read_vehicle_paths()
    pairs=sorted({tuple(sorted((a,b)))for a,b in edges})
    vertices=np.array([[*vertices[a][:2],*vertices[b][:2]]for a,b in pairs],float)
    lines=np.rint(vertices).astype('<i2')
    return base64.b64encode(lines.tobytes()).decode('ascii')

def panel(tag,version):
    template=tag if tag in ('unseen','far','roam')else 'sweeps'
    labels=(read(RUNS/template/'plan.json')['cases']if template!='sweeps'else read(RUNS/'sweeps/truth.json'))
    source={r['id']:r for r in labels}
    paths=RUNS/f'{version}-{tag}-scores.json'
    rows=read(paths)
    if len(rows)!=len(source)or {q['id']for q in rows}!=set(source):raise ValueError('Unfinished experiment')
    summary=[]
    for q in rows:
        meta=source[q['id']]
        summary.append(dict(id=q['id'],x=round(meta['pos'][0],1),y=round(meta['pos'][1],1),weather=q['label'],
            kind=meta.get('kind'),group=meta.get('group'),score='right'if success(q)else'wrong'if q['accepted']else'unknown',
            seconds=q['elapsed'],error=q.get('distance'),yaw=q.get('heading'),render=read(RUNS/template/(q['id']+'.json'))['seconds']))
    return dict(tag=tag,version=version.upper(),rows=summary)

def build():
    record=dossier()
    collection=[panel('unseen','g5')]
    if (RESULTS/'summary-first-g7-far.json').exists():
        grade=read(RESULTS/'summary-first-g7-far.json')
        if digest(RUNS/'g7-far.json')!=grade['result']:raise ValueError('First decisions changed')
        collection.insert(0,panel('far','g7'))
    if (RESULTS/'summary-first-g8-roam.json').exists():
        trial=read(RESULTS/'summary-first-g8-roam.json')
        if digest(RUNS/'g8-roam.json')!=trial['result']:raise ValueError('Different blind decisions')
        collection.insert(0,panel('roam','g8'))
    if (RUNS/'g6-unseen-scores.json').exists():collection.append(panel('unseen','g6'))
    collection.append(panel('survey','g5'))
    if (RUNS/'g6-survey-scores.json').exists():collection.append(panel('survey','g6'))
    summary=read(RESULTS/'summary-right-lane.json')['cases'][1]
    tested,metrics=physical_panel()
    dataset=dict(tracks=tested+[track(q)for q in record['runs']],metrics=metrics,missions=record['missions'],sets=collection,
                 clips=record['media'],lanes=summary['lanes'],roads=map_data())
    directory=HOME/'reports'
    if directory.resolve()!=directory.absolute():raise RuntimeError('Unexpected destination')
    text=(SOURCE/'board.html').read_text('utf-8')
    inline=json.dumps(dataset,ensure_ascii=False,separators=(',',':'),allow_nan=False).replace('</','<\\/')
    for token,value in (('/*STYLES*/',(SOURCE/'board.css').read_text('utf-8')),('/*SNAPSHOT*/',inline),('/*APP*/',(SOURCE/'board.mjs').read_text('utf-8'))):
        if text.count(token)!=1:raise RuntimeError('Invalid template')
        text=text.replace(token,value)
    path=directory/'field.html';stage=path.with_suffix('.staging')
    if path.is_symlink()or stage.is_symlink():raise RuntimeError('Output link')
    stage.write_text(text,'utf-8',newline='\n');stage.replace(path)
    print(path,path.stat().st_size,record['missions'])
if __name__=='__main__':build()
