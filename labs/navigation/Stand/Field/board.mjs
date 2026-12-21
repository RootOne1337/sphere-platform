'use strict';
const $=q=>document.getElementById(q);
const num=(v,d=0)=>Number(v).toLocaleString('ru-RU',{minimumFractionDigits:d,maximumFractionDigits:d});
const time=v=>Math.floor(v/60)+':'+String(Math.floor(v%60)).padStart(2,'0');
const weather={twilight:'Вечер и ночь',day:'День',night:'Ночь',fog:'Туман','mobile-slot':'Профиль игры',mixed:'Пропуски кадров'};
const tint={right:'#75e3bd',unknown:'#f6bf7d',wrong:'#fc817e'};
const label={right:'Верно',unknown:'Отказ',wrong:'Ошибка'};
function set(el,text){el.textContent=text;return el}
function make(tag,parent,text){
  const node=document.createElement(tag);parent.appendChild(node);
  return text===undefined?node:set(node,text)
}
function facts(parent,rows){
  parent.replaceChildren();
  rows.forEach(([a,b])=>{const cell=make('div',parent);make('span',cell,a);make('b',cell,b)})
}
function segment(id,callback){
  const group=$(id);
  for (const b of group.querySelectorAll('button')){
    if(!b.hasAttribute('aria-pressed'))b.setAttribute('aria-pressed','false');
    b.onclick=()=>{highlight(id,b.value);callback(b.value)}
  }
}
function highlight(id,active){
  for(const node of $(id).querySelectorAll('button'))node.setAttribute('aria-pressed',String(node.value===active))
}
function movie(k){
  const v=report.clips.find(a=>a.label===k),f=$('film');
  f.pause();f.src=v.url;f.load();
  replay(v,f);
  $('openMovie').href=f.src;
  set($('clipTitle'),v.title);set($('clipText'),v.detail);
  set($('clipMeta'),(v.source==='lab-engine'?'Офлайн-движок':'Android')+' · 1920 × 1080 · '+num(v.bytes/1e6,1)+' МБ');
  highlight('playlist',k)
}
function replay(v,f){
  const trip=report.tracks.find(x=>x.name===v.trip);
  const replayBox=$('replay'),chapters=$('chapterRow'),points=$('visitRow');
  replayBox.hidden=!trip;f.ontimeupdate=null;f.onseeked=null;$('traceNow').onclick=null;
  chapters.replaceChildren();points.replaceChildren();
  if(!trip)return;
  const seek=(parent,item,label)=>{
    const b=make('button',parent);
    b.type='button';b.value=item.at;b.setAttribute('aria-label',label+' · '+time(item.at));
    b.onclick=()=>{f.currentTime=item.at};
    return b
  };
  for(const x of v.chapters){
    const b=seek(chapters,x,x.label);
    make('span',b,time(x.at));make('strong',b,x.label)
  }
  make('span',points,'Точки');
  v.checkpoints.forEach((x,i)=>{
    const label='Точка '+(i+1)+' · отклонение '+num(100*x.metres)+' см';
    const b=seek(points,x,label);b.title=label+' · '+time(x.at);set(b,i+1)
  });
  const link=make('a',points,'Протокол ↗');
  link.href='../results/summary-sa-'+v.trip+'.json';link.target='_blank';link.rel='noopener';
  const at=()=>Math.min(f.currentTime+v.offset,trip.path.at(-1)[0]/10);
  const refresh=()=>{
    const ts=at()*10;
    const p=trip.path.find(x=>x[0]>=ts)||trip.path.at(-1);
    const step=['К скутеру','Посадка','Скутер','Высадка','К цели'][p[9]];
    const pass=v.checkpoints.filter(x=>f.currentTime>=x.at).length;
    set($('clipStage'),step+' · ≈ '+num(p[3]/10)+' м · '+pass+' из '+v.checkpoints.length+' точек');
    for(const b of points.querySelectorAll('button'))b.classList.toggle('passed',f.currentTime>=Number(b.value));
    for(const b of chapters.querySelectorAll('button'))b.classList.toggle('current',Math.abs(f.currentTime-Number(b.value))<2)
  };
  f.ontimeupdate=refresh;f.onseeked=refresh;
  $('traceNow').onclick=()=>{f.pause();chooseRoute(trip.name,at())};
  refresh()
}
function playlist(){
  set($('clipCount'),num(report.clips.length)+' видео');
  for(const v of report.clips){
    const button=make('button',$('playlist'));button.value=v.label;
    const poster=make('video',button);
    poster.setAttribute('aria-hidden','true');poster.muted=true;poster.preload='metadata';poster.playsInline=true;poster.src=v.url;
    const caption=make('div',button);make('strong',caption,v.title);
    make('small',caption,v.label+(v.source==='lab-engine'?' · Офлайн-движок':' · Android · Архив'));
    make('span',button,'≈ '+time(v.seconds)).className='mono'
  }
  segment('playlist',movie)
}
function comparePlaceResults(group='dual'){
  const {geometry,building,offset}=report.metrics;
  const base=group==='base';
  const world=base?report.metrics.globalSearch:offset.world,known=base?report.metrics.known:group==='dual'?offset.dual:offset.known;
  for(const id of ['proof','results','integrity'])$(id).replaceChildren();
  $('results').closest('.scoreScroll').scrollTop=0;
  set($('sourceMode'),group==='dual'?'Повтор на тех же 14 панорамах после настройки каталога. Глобальный поиск оставлен исходным для сравнения. Проверка на новых точках нужна отдельно.':base?'Контроль на семи исходных зонах стенда. При исключении нужной точки все семь попыток завершились отказом.':'Две новые позиции в каждом из семи районов. Изменены время, погода и направление. Стартовые площадки выбраны в лаборатории. Точки появления на сервере неизвестны.');
  const labels={yard:'Двор',town:'У стены',central:'Центр',outskirts:'Окраина',north:'Север',rural:'За городом',center4:'Квартал'};
  const valid=known.trials.filter(q=>q.onTime).map(q=>q.combined);
  for(const [a,b] of [[world.onTime+' / '+world.packets,'Без подсказки района'],[known.onTime+' / '+known.packets,'С каталогом мест'],
     [num(Math.max(...valid),2)+' с','Самый долгий старт из каталога'],[world.wrong+' / '+known.wrong,'Ложные старты · карта / каталог']]){
    const cell=make('div',$('proof'));make('b',cell,a);make('span',cell,b)
  }
  for(const example of world.trials){
    const scene=base?null:offset.plan.find(v=>v.id===example.id);
    const row=make('tr',$('results'));make('th',row,scene?labels[scene.fixture]+' · '+String(scene.light[0]).padStart(2,'0')+' ч':labels[example.id]);
    for(const trial of [example,known.trials.find(p=>p.id===example.id)]){
      const cell=make('td',row,trial.accepted?num(trial.combined,2)+' с':'Отказ');
      cell.style.color=trial.onTime?tint.right:trial.accepted?tint.wrong:tint.unknown;
      cell.title=trial.accepted?'По горизонтали '+num(trial.error*100,1)+' см, угол '+num(trial.degrees,2)+'°':'Нет подтверждения за '+num(trial.combined,2)+' с'
    }
  }
  for (const [title,description] of [
    ['Проверка прорисовки','Восстановлена дальность у '+num(geometry.previous.affected)+' размещений. У '+num(geometry.verifiedPlacements)+' сопоставленных объектов она совпадает с таблицами клиента. В последнем кадре на отметке 1:08 у пятиэтажки сохранились все '+building.triangles+' треугольника, включая плоскую крышу.'],
    ['Проекция камеры','На пяти обзорах из трёх видео клиента получили угол обзора около 115° по горизонтали. На ранних записях движка он составлял 70°. Угол и наклон измерены по совпадающим объектам в соседних кадрах.'],
    ['Ограничения стенда','Камера следует за головой персонажа в отдельном движке. Погода и физика требуют проверки в клиенте. Запуск Android с '+num(177)+' сверенными файлами кэша остановился на запросе с кодом 405.']
  ]){
    const card=make('div',$('integrity'));make('b',card,title);make('p',card,description)
  }
}
function inspectLayer(mode){
  const optics=mode==='lens';
  $('corrected').src=optics?'sa-lens-1.png':'sa-'+mode+'-after.png';
  $('before').src=optics?'sa-lens-0.png':'sa-'+mode+'-before.png';
  $('openResult').href=$('corrected').src;
  set($('matNote'),mode==='sky'?'Сравните левый край неба. Расширена только фоновая поверхность в стенде. Положение и угол обзора сохранены.':optics?'Одна позиция на стенде. Слева обзор 70°, справа 114,5° с наклоном вниз. По архивным панорамам Android оценка составляет около 115°.':mode==='leaf'?'Сравните кромку куста справа. На выделенном участке число голубых пикселей упало с 4 865 до 417.':'Перетащите линию по газону. На этом участке восстановлены исходные слои материала. Масштаб повторения ещё требует проверки на записи Android.');
  $('wipe').value=mode==='leaf'?79:mode==='sky'?14:50;wipe()
}
function wipe(){
  const n=Number($('wipe').value);$('before').style.clipPath='inset(0 '+(100-n)+'% 0 0)';$('edge').style.left=n+'%'
}
$('wipe').oninput=wipe;segment('material',inspectLayer);inspectLayer('ground');segment('setGroup',comparePlaceResults);comparePlaceResults();
const m=report.missions;
for(const [v,k]of [[num(m.distance/1000,2)+' км','Пеших маршрутов — '+m.ids.length],[num(m.stops)+' / '+m.planned,'Посещено точек'],[num(m.matched),'Сверок по изображению'],[num(m.ready.min,2)+'–'+num(m.ready.max,2)+' с','От начала съёмки до плана']]){
  const el=make('div',$('walking'));make('b',el,v);make('span',el,k)
}
for(const [title,body]of [
  ['Крайняя правая полоса','На '+num(report.lanes.visible)+' м ровного движения обе границы видны под всем корпусом скутера. Выездов за линии в тумане не обнаружено. Минимальный зазор составил '+num(report.lanes.body.min,2)+' м.'],
  ['Где осталась неопределённость','На '+num(report.lanes.unknown,1)+' м не хватило разметки. Ещё '+num(report.lanes.transition,1)+' м заняли перестроения и '+num(report.lanes.approach,1)+' м — подход к перекрёсткам по внутренней полосе. Одной дорожной оси для проверки полос недостаточно.']
]){
  const el=make('div',$('laneStory'));make('b',el,title);make('p',el,body)
}
const rawRoads=Uint8Array.from(atob(report.roads),x=>x.charCodeAt(0));
const roads=new Int16Array(rawRoads.buffer);
function setup(canvas){
  const w=canvas.clientWidth,h=canvas.clientHeight,ratio=Math.min(2,window.devicePixelRatio||1);
  canvas.width=Math.round(w*ratio);canvas.height=Math.round(h*ratio);
  const c=canvas.getContext('2d');c.scale(ratio,ratio);
  c.fillStyle='#0e181f';c.fillRect(0,0,w,h);
  c.beginPath();for(let x=0;x<w;x+=37){c.moveTo(x,0);c.lineTo(x,h)}
  for(let y=0;y<h;y+=37){c.moveTo(0,y);c.lineTo(w,y)}
  c.lineWidth=.65;c.strokeStyle='#1b2a33';c.stroke();return [c,w,h]
}
function viewport(w,h,pts,gutter=45){
  const xs=pts.map(a=>a[0]),ys=pts.map(a=>a[1]);
  const x0=Math.min(...xs),x1=Math.max(...xs),y0=Math.min(...ys),y1=Math.max(...ys);
  const k=Math.max(.001,Math.min((w-2*gutter)/Math.max(x1-x0,5),(h-2*gutter)/Math.max(y1-y0,5)));
  return {x:v=>w*.5+(v-(x0+x1)*.5)*k,y:v=>h*.5-(v-(y0+y1)*.5)*k,k}
}
function network(c,w,h,v,global=false){
  c.beginPath();
  for(let i=0;i<roads.length;i+=4){
    const x=v.x(roads[i]),y=v.y(roads[i+1]);
    if(x<-100||x>w+100||y<-100||y>h+100)continue;
    c.moveTo(x,y);c.lineTo(v.x(roads[i+2]),v.y(roads[i+3]));
  }
  c.lineCap='round';c.lineJoin='round';c.strokeStyle=global?'#314754':'#1f303a';c.lineWidth=global?1.2:Math.min(14,Math.max(3,8.5*v.k));c.stroke();
  if(!global){c.lineWidth=1;c.strokeStyle='#354954';c.stroke()}
}
function spot(c,x,y,r,fill,border='#0b1318',thick=2){
  c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.fillStyle=fill;c.fill();
  if(thick){c.lineWidth=thick;c.strokeStyle=border;c.stroke()}
}
let route,run=false,clock=0,baseFrame,routeCanvas,view;
function baseMap(){
  const target=$('route'),[c,w,h]=setup(target);
  const coords=route.path.map(p=>[p[1]/10,p[2]/10]);view=viewport(w,h,coords,w<490?42:60);
  network(c,w,h,view);
  c.beginPath();coords.forEach((p,i)=>c[i?'lineTo':'moveTo'](view.x(p[0]),view.y(p[1])));
  c.strokeStyle='#070e14';c.lineWidth=7;c.stroke();c.strokeStyle='#668391';c.lineWidth=3.5;c.stroke();
  const bar=[5,10,20,50,100,200,500].filter(d=>d*view.k<95).pop()||5;
  c.strokeStyle='#78909f';c.lineWidth=2;c.beginPath();c.moveTo(18,h-20);c.lineTo(18+bar*view.k,h-20);c.stroke();
  c.fillStyle='#a9bdc7';c.font='12px Segoe UI';c.fillText(bar+' м',18,h-28);
  routeCanvas=document.createElement('canvas');routeCanvas.width=target.width;routeCanvas.height=target.height;
  routeCanvas.getContext('2d').drawImage(target,0,0);paintRoute()
}
function paintRoute(){
  const canvas=$('route'),c=canvas.getContext('2d'),a=route.path,len=a.length;
  const i=Math.round(Number($('slider').value)),p=a[i];
  const w=canvas.clientWidth,h=canvas.clientHeight;
  c.drawImage(routeCanvas,0,0,w,h);
  const px=i=>view.x(a[i][1]/10),py=i=>view.y(a[i][2]/10);
  const accent=route.kind==='ride'||p[9]===2?tint.unknown:tint.right;
  c.beginPath();for(let j=0;j<=i;j++)c[j?'lineTo':'moveTo'](px(j),py(j));
  c.strokeStyle=accent;c.lineWidth=3.6;c.stroke();
  if(route.transfer){
    for(let k=0;k<5;k++){
      c.beginPath();
      for(let j=1;j<=i;j++)if(a[j][9]===k){c.moveTo(px(j-1),py(j-1));c.lineTo(px(j),py(j))}
      c.strokeStyle=k===2?tint.unknown:tint.right;c.lineWidth=3.6;c.stroke()
    }
  }
  const here=route.stops.filter(s=>s<=i).length-1;
  route.stops.forEach((s,j)=>{
    let x=px(s),y=py(s);const last=j===route.stops.length-1,done=s<=i;
    const overlap=last&&Math.hypot(x-px(0),y-py(0))<22;
    if(overlap)x+=23;
    spot(c,x,y,10.5,done?accent:'#223844',done?'#10232b':'#b0c5d3',1.5);
    c.font='600 11px Segoe UI';c.fillStyle=done?'#0c161b':'#edf4f6';c.textAlign='center';c.fillText(String(j+1),x,y+3.8);
    const el=$('stops').children[j];el.className=j===here?'here':done?'passed':'';
  });
  const x=px(i),y=py(i);
  spot(c,x,y,20,accent+'25',accent+'9a',1);
  c.save();c.translate(x,y);c.rotate(-p[5]*Math.PI/180);
  c.beginPath();c.moveTo(13,0);c.lineTo(-8,-8);c.lineTo(-5,0);c.lineTo(-8,8);c.closePath();
  c.fillStyle='#fff';c.fill();c.strokeStyle='#08141d';c.lineWidth=1.6;c.stroke();c.restore();
  set($('elapsed'),time(p[0]/10));set($('runtime'),time(a[len-1][0]/10));
  const bike=route.kind==='ride'||p[9]===2;
  if(route.transfer)set($('sceneType'),weather[route.preset]+' · '+['К скутеру','Посадка','Скутер','Высадка','К цели'][p[9]]+' · '+route.rate+' Гц');
  for(const [j,text]of [num(p[3]/10,1)+' м',num(p[4]*(bike?.036:.01),1)+(bike?' км/ч':' м/с'),p[7]?num(p[6]/10,1)+' см':'Пропуск',num(p[8])+' / '+num(route.images)].entries())set($('readout').children[j].lastChild,text)
}
for(const s of ['Пройдено','Скорость','Ошибка позиции','Сверка']){
  const e=make('div',$('readout'));make('span',e,s);make('b',e)
}
function pause(){run=false;cancelAnimationFrame(baseFrame);set($('run'),'▶');$('run').setAttribute('aria-label','Воспроизвести траекторию')}
function chooseRoute(name,at=0){
  pause();route=report.tracks.find(r=>r.name===name);
  highlight('kind',route.kind);
  $('track').replaceChildren();report.tracks.filter(r=>r.kind===route.kind).forEach(r=>$('track').add(new Option(r.title,r.name)));
  $('track').value=name;
  set($('sceneType'),weather[route.preset]+' · '+(route.kind==='ride'?'Скутер':route.kind==='engine'?'Движок':'Пешком')+' · '+route.rate+' Гц');
  set($('finish'),route.status==='arrived'?'Финиш':'Остановка');
  $('finish').classList.toggle('stopped',route.status!=='arrived');
  $('range').innerHTML=num(route.metres,1)+' <em>м</em>';
  const items=[['Точки маршрута',route.stops.length+' / '+route.expected],[route.mode==='route'?'Старт по кадру':'Старт с обзором',num(route.first,2)+' с']];
  if(route.plan)items.push([route.transfer?'Подготовка пути':'Построение пути',num(route.plan,2)+' с']);
  if(route.ready)items.push(['До первого нажатия',num(route.ready,2)+' с']);
  if(route.planned)items.push(['Длина плана',num(route.planned,1)+' м']);
  items.push(['Загрузка индекса',num(route.preload,2)+' с']);
  if(route.sceneLoad!=null)items.push(['Подготовка сцены',num(route.sceneLoad,2)+' с']);
  if(route.missing>0)items.push(['Пробел слоя покрытия',num(route.missing,2)+' м']);
  if(route.untyped>0)items.push(['Покрытие без метки',num(route.untyped,2)+' м']);
  items.push(['Сверки',num(route.matched)+' / '+num(route.images)],['Ошибка на 95% шагов','до '+num(route.p95*100,1)+' см'],['Ошибка у целей',route.worstStop==null?'Нет замера':'до '+num(route.worstStop*100,1)+' см']);
  if(route.transfer)items.push(['Поездка',num(route.drive,1)+' м'],['До конечной цели',route.target==null?num(route.remaining,1)+' м по прямой':num(route.target*100,0)+' см'],['Без видимой оси',num(route.unmarked,1)+' м']);
  if(route.transfer && route.overlap!=null)items.push(['За разметкой',num(route.overlap,2)+' м'],['За осью графа',num(route.graphCross,2)+' м'],['Пешком по дороге',num(route.footRoad,1)+' м'],['Восстановлений позиции',num(route.relocks)]);
  if(route.floor){
    const f=route.floor;
    items.push(['Тротуар и мощение',num(f.confirmed,1)+' м'],['Проезжая часть',num(f.road,1)+' м'],['Нет точной классификации',num(f.overlap+f.unsupported+f.other,1)+' м']);
  }
  facts($('routeFacts'),items);
  $('stops').replaceChildren();route.stops.forEach((s,i)=>{
    const b=make('button',$('stops'),String(i+1));b.title='Точка '+(i+1)+' · '+time(route.path[s][0]/10);
    b.onclick=()=>{pause();$('slider').value=s;paintRoute()}
  });
  set($('limitations'),route.plan?'Путь построен после получения позиции по кадрам. Указана ошибка внутри симулятора.':'Готовый маршрут, старт по панораме и дальнейшая коррекция по камере. Погрешность измерена внутри симулятора.');
  if(route.kind==='engine'){
    const why=route.health&&route.health[1]===0?' Проход прерван при нулевом здоровье персонажа.':route.overlap>0?' Заезд провален. Часть скутера пересекла осевую.':route.reason==='unsafe restart'?' После восстановления позиции скутер направлен за пределы полосы. Газ заблокирован.':route.status==='stopped'?' Не удалось подтвердить следующую позицию.':'';
    const coverage=route.floor?' Покрытие сверено по центральной линии фактического пути.':'';
    const mode=({route:'Готовая линия и локальный индекс.',world:'Старт без подсказки района.',catalogue:'Поиск среди семи заданных мест.'})[route.mode];
    set($('limitations'),mode+' Позиция сверяется с журналом движка после испытания.'+why+coverage)
    if(route.transfer)set($('limitations'),(route.mode==='world'?'Поиск по всей карте.':'Поиск среди '+route.places+' зон.')+' Заданы координаты скутера, промежуточные точки и цель. Выбор высадки по тротуару. '+(route.network?'Путь рассчитан по графу дорог с направлениями движения. ':'Доступны два обследованных направления. ')+'На пешем участке сверяется положение тела, в поездке отслеживается камера. При посадке и высадке есть пропуск измерений. Разметка и ось дорожного графа могут расходиться.'+(route.graphMin<0?' Габарит скутера зашёл за ось графа на '+num(-route.graphMin*100,0)+' см.':'')+why);
  }
  const next=route.path.findIndex(p=>p[0]>=at*10);
  $('slider').max=route.path.length-1;$('slider').value=next<0?route.path.length-1:next;baseMap()
}
$('track').onchange=e=>chooseRoute(e.target.value);
segment('kind',k=>chooseRoute(report.tracks.find(r=>r.kind===k).name));
$('slider').oninput=()=>{pause();paintRoute()};
$('run').onclick=()=>{
  if(run){pause();return}
  if($('slider').value===$('slider').max)$('slider').value=0;
  let t=route.path[Number($('slider').value)][0]/10;
  clock=performance.now();run=true;set($('run'),'Ⅱ');$('run').setAttribute('aria-label','Пауза');
  function tick(now){
    if(!run)return;
    t+=Math.min(.2,(now-clock)/1000)*Number($('rate').value);clock=now;
    let i=Number($('slider').value);
    while(i+1<route.path.length&&route.path[i+1][0]<=t*10)i++;
    $('slider').value=i;paintRoute();
    if(i===route.path.length-1){pause();return}
    baseFrame=requestAnimationFrame(tick)
  }
  baseFrame=requestAnimationFrame(tick)
};

let subset=[],mapPoints=[],lighting='all';
function quantile(values,f){
  const v=values.slice().sort((a,b)=>a-b),k=(v.length-1)*f;
  return v[Math.floor(k)]+(k%1)*(v[Math.ceil(k)]-v[Math.floor(k)])
}
for(const [i,d]of report.sets.entries()){
  const condition=d.tag==='roam'?'80 новых мест':d.tag==='survey'?'18 мест × 4 профиля':d.tag==='unseen'?(d.version==='G5'?'72 новых места':'Повтор 72 мест'):d.tag==='far'&&d.version==='G7'?'160 новых мест':'Повтор 160 мест';
  $('series').add(new Option(d.version+' · '+condition,i))
}
function coverage(){
  const [c,w,h]=setup($('city')),v=viewport(w,h,[[-3080,-3030],[3030,3410]],w<480?32:43);
  network(c,w,h,v,true);
  const selected=$('case').value;
  mapPoints=[];
  for(const z of subset){
    const same=subset.filter(p=>p.x===z.x&&p.y===z.y);
    const phi=Math.PI*2*same.indexOf(z)/same.length;
    const r=same.length>1?5:0,x=v.x(z.x)+r*Math.cos(phi),y=v.y(z.y)+r*Math.sin(phi);
    mapPoints.push([x,y,z.id]);
    spot(c,x,y,selected===z.id?6:same.length>1?3.5:4.7,tint[z.score],selected===z.id?'#fff':'#0a1119',1.5)
  }
  const hit=mapPoints.find(k=>k[2]===selected);
  if(!hit)return;
  const [x,y]=hit,el=subset.find(q=>q.id===selected);
  spot(c,x,y,11,'transparent',tint[el.score],1.6);
  const tx=x>w-86?x-76:x+16,ty=y<65?y+21:y-35;
  c.fillStyle='#061117';c.fillRect(tx,ty,64,26);
  c.fillStyle='#fff';c.font='600 13px Consolas, monospace';c.textAlign='center';c.fillText(selected,tx+32,ty+17);
  const timing=el.seconds+el.render;
  const desc=el.score==='unknown'?'Позиция не подтверждена.':('Ошибка '+num(el.error*100,2)+' см и '+num(el.yaw,2)+'°.');
  set($('caseinfo'),weather[el.weather]+(el.kind?' · '+(el.kind==='ride'?'Дорога':'Пешком'):'')+' · '+num(el.seconds,2)+' с поиска, '+num(timing,2)+' с со съёмкой. '+desc)
}
$('case').onchange=coverage;
$('city').onclick=e=>{
  let d=30,found=null;
  for(const [x,y,id]of mapPoints){
    const diff=Math.hypot(e.offsetX-x,e.offsetY-y);
    if(diff<d){d=diff;found=id}
  }
  if(found){$('case').value=found;coverage()}
};
function recount(){
  const data=report.sets[Number($('series').value)];
  const menu=$('where');
  for(const opt of menu.options){
    opt.disabled=opt.value!=='all'&&!data.rows.some(q=>q.kind===opt.value||q.group===opt.value);
  }
  if(menu.selectedOptions[0].disabled)menu.value='all';
  menu.hidden=data.tag==='survey';
  subset=data.rows.filter(q=>(lighting==='all'||q.weather===lighting)&&(menu.value==='all'||q.kind===menu.value||q.group===menu.value));
  const a=subset.filter(z=>z.score==='right'),b=subset.filter(z=>z.score==='unknown'),c=subset.filter(z=>z.score==='wrong');
  const times=subset.map(z=>z.seconds);
  $('score').innerHTML=a.length+' <em>из '+subset.length+' верно</em>';
  set($('sample'),data.version+' · '+(weather[lighting]||'Все условия'));
  $('strip').replaceChildren();
  [a,b,c].forEach((list,i)=>{if(list.length){const el=make('div',$('strip'));el.style.flex=String(list.length);el.style.background=Object.values(tint)[i]}});
  facts($('scores'),[['Отказы',b.length],['Ошибочные старты',c.length],['Верно за 10 с со съёмкой',a.filter(z=>z.seconds+z.render<=10).length+' / '+subset.length],
    ['Медиана поиска',num(quantile(times,.5),2)+' с'],['95-й процентиль',num(quantile(times,.95),2)+' с']]);
  $('case').replaceChildren();
  for(const item of [...b,...c,...a])$('case').add(new Option(item.id+' · '+weather[item.weather]+' · '+label[item.score],item.id));
  set($('experiment'),data.tag==='survey'?'Четыре условия в каждом из 18 ранее изученных мест. На карте точки одного места разведены для выбора.':data.tag==='unseen'&&data.version!=='G5'?'Повтор знакомых мест после разбора ошибок. Сравните с первым результатом G5.':'Места определены до съёмки и отложены для независимой проверки.');
  if(data.tag==='far'||data.tag==='roam')set($('experiment'),data.version==='G8'?'Первая попытка на 80 новых точках. Между ними не меньше 120 м. До прежних точек минимум 105 м. По 20 разных мест на каждый из четырёх вариантов освещения. Обзоры собраны в упрощённой модели карты.':data.version==='G7'?'Первая попытка на 160 точках. Между ними не меньше 125 м. В каждом профиле погоды 40 разных мест.':'Повтор после разбора ошибок. Первая попытка сохранена в серии G7.');
  coverage()
}
$('where').onchange=recount;
$('series').onchange=recount;
segment('weather',v=>{lighting=v;recount()});
let site='waterfront',effect='cross1';
function compareGame(){
  const item=report.metrics.cross.find(k=>k.meta.tag===effect+'-'+site);
  const a=item.meta,b=item.frame;
  const client=$('androidStill'),stand=$('standStill');
  client.src='android-'+site+'.jpg';stand.src=a.tag+'.png';
  $('androidLink').href=client.src;$('standLink').href=stand.src;
  set($('pairStamp'),a.reference.id+' · '+num(a.reference.time,2)+' с');
  set($('pairTime'),String(a.light[0]).padStart(2,'0')+' ч · погода '+a.light[1]);
  $('crossStats').replaceChildren()
  for (const [title,value] of [
      ['Яркость Android',num(b.android.mean,1)],['Яркость стенда',num(b.stand.mean,1)],
      ['Среднее расхождение яркости',num(b.grayMAE,1)],['Совпавшие углы',num(b.localFlow.near)+' / '+num(b.localFlow.total)]]){
    const row=make('div',$('crossStats'));make('b',row,value);make('span',row,title)
  }
}
segment('pairSite',v=>{site=v;compareGame()});
segment('pairMode',v=>{effect=v;compareGame()});
compareGame();
function compare(i){
  $('raw').src='../results/field/station-sensor-'+i+'.jpg';
  $('scene').src='../results/field/station-reference-'+i+'.jpg'
}
segment('perspective',compare);
$('compare').oninput=e=>{const n=Number(e.target.value);$('raw').style.clipPath='inset(0 '+(100-n)+'% 0 0)';$('slice').style.left=n+'%'};
playlist();movie(report.clips[0].label);if(!route)chooseRoute(report.tracks[0].name);compare(0);recount();
new ResizeObserver(()=>{baseMap();coverage()}).observe($('route'));
new ResizeObserver(coverage).observe($('city'));
function startDistricts(){
  const issue={acquisition:'Кадры не складываются в неподвижный обзор.',shortlist:'Не найден подходящий район среди проверенных мест.',order:'Ближайшая гипотеза не дошла до точной проверки.',fit:'Не подтверждена геометрия улицы.',verification:'Проверка по независимым ракурсам отклонила близкую позицию.',slow:'Позиция точная, ответ занял больше 10 секунд.',false:'Обнаружена ошибка в координатах или направлении.',no_test:'Нет проверенной гипотезы.',success:'Старт подтверждён.'};
  const names={sparse:'Мало объектов',medium:'Средняя плотность',dense:'Плотная застройка'};
  const light={1:'День',4:'Сумерки',9:'Туман',8:'Ночь'};
  const series=report.metrics.districts;
  let active=series.at(-1),selected=null;
  function show(item){
    selected=item.id;
    const r=item.result;
    highlight('districtCells',item.id);
    set($('siteTitle'),'№ '+item.id.slice(-2)+'  ·  '+light[item.light[1]]+'  ·  '+names[item.district]);
    set($('siteLabel'),num(r.combined,2)+' с');
    $('districtFrames').replaceChildren();
    item.frames.forEach((url,j)=>{
      const link=make('a',$('districtFrames'));link.href=url;link.target='_blank';link.rel='noopener';
      const frame=make('img',link);frame.alt='Точка '+selected.slice(-2)+', кадр '+(j+1);frame.src=url;
    });
    let text=issue[item.issue];
    if(item.id==='district-09')text+=' Старт оказался внутри корпуса пятиэтажки. Сетка для ходьбы ошибочно разрешала проход.';
    if(item.drift>.1)text+=' Камера сместилась по высоте на '+num(item.drift,2)+' м.';
    if(r.accepted)text+=' Ошибка '+num(100*r.error,1)+' см по горизонтали и '+num(r.degrees,2)+'° по курсу.';
    if(!item.first)text+=' Потребовалась повторная съёмка.';
    set($('siteDetail'),text);
    set($('siteSource'),'Эталонные координаты старта для проверки  ·  '+item.start.map(v=>num(v,2)).join('  /  ')+'  ·  Крупных объектов в 85 м  ·  '+item.nearby);
  }
  function draw(){
    const filter=$('density').value;
    const rows=active.rows.filter(x=>filter==='all'||filter===x.district);
    $('districtCells').replaceChildren();$('districtStats').replaceChildren();
    const counts=[rows.filter(x=>x.result.onTime&&x.first).length,rows.filter(x=>x.result.onTime).length,rows.filter(x=>!x.result.accepted).length,rows.filter(x=>x.result.accepted&&!x.result.accurate).length];
    for(const [j,label] of ['За 10 с с первой съёмки','За 10 с с учётом пересъёмок','Без ответа','Ложный адрес'].entries()){
      const cell=make('div',$('districtStats'));make('b',cell,counts[j]+' / '+rows.length);make('span',cell,label)
    }
    for(const item of rows){
      const b=make('button',$('districtCells'));
      b.value=item.id;
      const r=item.result;
      const verdict=r.onTime?'right':r.accepted&&!r.accurate?'wrong':'unknown';
      b.style.setProperty('--flag',tint[verdict]);
      make('span',b,'№ '+item.id.slice(-2)+(item.first?'':' *'));
      make('b',b,r.accepted?num(r.combined,2)+' с':'Отказ');
      make('span',b,light[item.light[1]]);
      b.onclick=()=>show(item);
    }
    show(rows.find(x=>x.id===selected)||rows.find(x=>x.result.onTime)||rows[0]);
    const times=rows.filter(x=>x.result.accurate).map(x=>x.result.combined).sort((a,b)=>a-b);
    const middle=times.length?(times[Math.floor(times.length/2)]+times[Math.floor((times.length-1)/2)])/2:null;
    set($('districtTiming'),middle===null?'Нет верных ответов':'Время верных ответов от '+num(times[0],2)+' до '+num(times.at(-1),2)+' с. Медиана '+num(middle,2)+' с.');
    set($('districtLimits'),active.explanation+' '+'Звёздочкой помечена пересъёмка после разрыва потока. Для неё время отсчитывается заново. Загрузка карты '+num(active.verdict.startup,2)+' с отдельно. Условия заданы на офлайн-стенде.');
  }
  for(const [i,v]of series.entries()){
    const b=make('button',$('districtRun'),v.title);
    b.value=v.id;
  }
  segment('districtRun',k=>{active=series.find(v=>v.id===k);draw()});
  highlight('districtRun',active.id);$('density').onchange=draw;draw();
}
startDistricts();
function coverageNote(){
  const groups=['range','factor','season'];
  const sets=key=>groups.map(group=>report.metrics.paired.find(x=>x.version===key+'-'+group+'-a'));
  const early=sets('single'), later=sets('visible');
  if([...early,...later].some(x=>!x))return;
  const sum=(arr,key)=>arr.reduce((v,r)=>v+r.first[key],0);
  const packets=arr=>arr.flatMap(x=>x.sites.flatMap(s=>s.views.map(v=>v.packet)));
  const ids=packets(early);
  if(ids.length!==288||new Set(ids).size!==288||!packets(later).every((n,i)=>n===ids[i]))return;
  const total=(arr)=>arr.reduce((v,r)=>v+r.always,0);
  set($('pairedAll'),'Группы 4–6 · 72 места, 288 обзоров. За 10 с с первой попытки '+sum(early,'onTime')+
    ', после доработки на тех же кадрах '+sum(later,'onTime')+'. Найдены во всех четырёх режимах '+total(later)+
    ' из 72 мест. Ошибочных координат при повторе '+sum(later,'wrong')+'. Время загрузки карты учитывается отдельно.');
}
coverageNote();
function compareWeather(value=String(report.metrics.paired.length-1)){
  const data=report.metrics.paired[Number(value)];
  $('pairedProtocol').href='../results/summary-sa-paired-'+data.version+'.json';
  highlight('pairedMethod',value);
  set($('pairedModeText'),data.subtitle);
  const g=data.first, all=data.sites;
  const groups={all,varies:all.filter(s=>s.count>0&&s.count<4),passed:all.filter(s=>s.count===4),none:all.filter(s=>!s.count)};
  const light=c=>{
    const time=String(c.hour).padStart(2,'0')+':00';
    return time+' · '+(c.weather===9?'Туман':'Погода '+String(c.weather).padStart(2,'0'));
  };
  const lightBox=$('lightStrip');lightBox.replaceChildren();
  for(const slot of data.exposures){
    const cell=make('div',lightBox),s=slot.first;
    make('span',cell,light(slot));
    make('b',cell,s.onTime+' / '+slot.total);
    const line=make('div',cell);
    for(const site of all){
      const k=data.exposures.indexOf(slot),shot=site.views[k];
      make('i',line).style.background=shot.onTime&&!shot.fail?tint.right:shot.accepted&&!shot.accurate?tint.wrong:tint.unknown
    }
    const p=s.confirmedSeconds;
    make('small',cell,p&&p.p50!=null?'Медиана '+num(p.p50,2)+' с':'Нет верных ответов')
  }
  const note=$('repeatNote');note.hidden=true;
  const previous=report.metrics.paired[Number(value)-1];
  if(data.known&&previous){
    const baseline=new Map(previous.sites.flatMap(x=>x.views).map(x=>[x.packet,!!x.onTime&&!x.fail]));
    const allShots=all.flatMap(x=>x.views);
    if(allShots.every(x=>baseline.has(x.packet))){
      const gain=allShots.filter(x=>!baseline.get(x.packet)&&x.onTime&&!x.fail).length;
      const loss=allShots.filter(x=>baseline.get(x.packet)&&(!x.onTime||x.fail)).length;
      note.hidden=false;set(note,'На тех же кадрах · раньше '+previous.first.onTime+' из 96, теперь '+g.onTime+' из 96. Новых успехов '+gain+', утрачено '+loss+'.')
    }
  }
  const index=i=>String(i+1).padStart(2,'0');
  const state=v=>v.fail?'Нет кадра':v.onTime?'Найдено':v.accurate?'Позже 10 с':v.accepted?'Ошибка':'Отказ';
  const colour=v=>tint[v.fail?'unknown':v.onTime?'right':v.accepted&&!v.accurate?'wrong':'unknown'];
  let shown=all, active=groups.varies[0]||all[0];
  facts($('pairMain'),[['Верно за 10 с',g.onTime+' / 96'],['Ложных адресов',g.wrong],['Все четыре режима',data.always+' / 24'],['Ни одного успеха',data.never+' / 24']]);
  function pick(id){
    active=all.find(p=>p.id===Number(id));
    highlight('pairedPlace',String(active.id));
    set($('pairHeading'),'Место '+index(active.id)+' · '+active.count+' из 4');
    const box=$('pairViews');
    box.replaceChildren();
    for(const [j,v]of active.views.entries()){
      const c=data.exposures[j],label=light(c);
      const card=make('article',box);
      make('h3',card,label);
      const a=make('a',card);a.href=v.image;a.target='_blank';a.rel='noopener';
      const image=make('img',a);image.src=v.image;image.alt='Первый кадр обзора '+index(active.id)+' · '+label;
      const title=make('strong',card,state(v)+' · '+num(v.combined,2)+' с');
      title.style.color=colour(v);
      make('p',card,v.accepted?'Ошибка '+num(v.error,2)+' м · '+num(v.degrees,2)+'°':'Координаты не выданы');
      make('p',card,'Обзор '+num(v.scan,2)+' с · поиск '+num(v.processing,2)+' с');
      const p=make('p',card,'По серии '+c.first.onTime+' из '+c.total);p.className='pTotal';
      const bar=make('span',p);bar.className='pBar';make('span',bar).style.width=(100*c.first.onTime/c.total)+'%';
    }
    $('pairNext').hidden=shown.length<2;
  }
  function display(mode){
    shown=groups[mode];
    $('pairedPlace').replaceChildren();
    for(const s of shown){
      const b=make('button',$('pairedPlace'),index(s.id));b.value=String(s.id);
      b.setAttribute('aria-label','Место '+index(s.id)+', успешно '+s.count+' из 4');
      const dots=make('span',b);
      for(const row of s.views)make('i',dots).style.background=colour(row);
    }
    segment('pairedPlace',pick);
    pick(shown.includes(active)?active.id:shown[0].id);
  }
  for(const b of $('pairSelect').querySelectorAll('button')){
    const count=groups[b.value].length;
    b.disabled=!count;b.textContent=b.textContent.split(' · ')[0]+' · '+count;
  }
  $('pairNext').onclick=e=>{e.preventDefault();pick(shown[(shown.indexOf(active)+1)%shown.length].id)};
  segment('pairSelect',display);highlight('pairSelect','all');display('all');
  set($('pairTip'),'Полоски под номером соответствуют четырём режимам слева направо. Нажмите на кадр, чтобы открыть его.');
  const clock=g.confirmedSeconds, pace=clock&&clock.p50!=null?'Среди верных ответов медиана '+num(clock.p50,2)+' с, 95-й процентиль '+num(clock.p95,2)+' с. ':'';
  set($('pairLimits'),pace+'Один старт и направление во всех четырёх обзорах. Каждая карточка указывает время и режим погоды офлайн-движка. Для успеха нужны ошибка до 2 м и 5° и ответ за 10 с с начала съёмки. '+(data.known?'Эти записи использовались при настройке. ':'')+(data.startup!=null?'Загрузка карты и прогрев заняли ещё '+num(data.startup,1)+' с перед серией. ':'')+'Зелёный означает успех, жёлтый — отказ или опоздание, красный — ложный адрес.');
}
report.metrics.paired.forEach((s,i)=>{make('button',$('pairedMethod'),s.title).value=String(i)});
segment('pairedMethod',compareWeather);compareWeather();
function openingReport(){
  const data=report.metrics.opening;
  const title={first:'165 мс',second:'270 мс',third:'270 мс и объекты','settle-b':'Проверка резкости'};
  const mode=$('openingMode');
  let chosen=18;
  for(const name of Object.keys(data)){
    const b=make('button',mode,title[name]||name);b.value=name;
  }
  function show(tag){
    highlight('openingMode',tag);
    const group=data[tag], rows=group.observations;
    $('openReceipt').href='../results/summary-sa-opening-'+tag+'.json';
    facts($('openingSummary'),[
      ['Исходных видео',group.count],['Широкий поворот',rows.filter(r=>r.peak>=55).length],
      ['Запущен поиск',group.able],['Подтверждено до 10 с',group.timely+' / '+group.count]
    ]);
    const grid=$('openingGrid');
    grid.replaceChildren();
    function detail(row){
      chosen=row.index;highlight('openingGrid',String(chosen));
      const label='R'+String(chosen).padStart(2,'0');
      const code=row.reason,fix=row.fix, wasShort=code==='short turn';
      const reason=wasShort?'Недостаточный поворот':code==='Disconnected bearing graph'?'Потеря связи между кадрами':code==='view already stale'?'Обзор устарел':code==='unconfirmed'?'Позиция не подтвердилась':'Нет пригодной калибровки';
      set($('openingTag'),label+'   /   '+num(row.peak,1)+'° максимальный охват   ·   '+row.scanned+' кадров');
      set($('openingResult'),fix?'Положение камеры за '+num(row.elapsed,2)+' с':reason);
      let text=fix?'Оценка XYZ  '+fix.cameraXYZ.map(q=>num(q,2)).join('  ·  ')+' м. Совпало ракурсов '+fix.frames.length+' при разбросе '+num(fix.diameter*100,1)+' см. Это согласованность кадров одной записи.'+(fix.instances?' Совпали '+fix.points+' деталей на объектах, число моделей '+fix.families+'.':''):
        wasShort?'В начале записи не хватило разных направлений для поиска по карте. Координаты не выдавались.':
        code==='unconfirmed'?'Проверка по независимым углам не дала единственного надёжного результата. Координаты не выдавались.':'Кадры не образовали надёжный обзор. Поиск по карте не запускался.';
      if(fix&&fix.replacement!=null)text+=' Кадр '+row.refocus.initial+' проверен по более резкому кадру '+fix.replacement+'. Разница углов '+num(row.refocus.angle,2)+'°. Оба учитываются как один ракурс.';
      set($('openingText'),text);
      const bar=$('openingLine'),times=$('openingTimes');
      bar.replaceChildren();times.replaceChildren();
      const names=['Видео и отбор','Калибровка','Поиск и проверка'];
      const colors=['#8ebef6','#f6bf7d','#75e3bd'];
      const parts=[row.ready,row.calibration||0,row.map||0];
      const width=Math.max(10,parts.reduce((a,b)=>a+b,0));
      for(const [i,t] of parts.entries()){
        if(!t)continue;
        const line=make('span',bar);line.style.cssText='width:'+t/width*100+'%;background:'+colors[i];
        make('span',times,names[i]+'  '+num(t,2)+' с').style.color=colors[i];
      }
    }
    for(const row of rows){
      const id='R'+String(row.index).padStart(2,'0');
      const cell=make('button',grid,id);cell.value=String(row.index);
      cell.dataset.event=row.confirmed?'fix':row.peak>=55?'refused':'short';
      make('span',cell,row.confirmed?num(row.elapsed,2)+' с':row.peak>=55?'Нет ответа':num(row.peak,1)+'°');
      cell.onclick=()=>detail(row);
    }
    detail(rows.find(r=>r.index===chosen)||rows[0]);
    set($('openingScope'),'Основной шаг '+num(group.step*1000)+' мс. '+(group.settle?'Соседние кадры проверяются на резкость. ':'')+'Поиск получает кадры по порядку. Время подготовки карты '+num(group.warmUp,1)+' с вынесено отдельно. Во всех сериях повторяются записи, в них встречаются одни и те же места. Разброс оценок одной камеры не измеряет точность на сервере.');
  }
  segment('openingMode',show);show(Object.keys(data).at(-1))
}
openingReport();

function streetCheck(){
  const stages=report.metrics.streets;
  let index=17;
  const number=i=>'№ '+String(i).padStart(2,'0');
  function label(r){
    if(r.checked)return 'План прошёл проверку';
    if(r.connected)return 'Есть путь с нарушением';
    if(r.reason.includes('turn sequence'))return 'Нет допустимой связки поворотов';
    if(r.reason.includes('Static obstacle'))return 'Дорогу перекрывает препятствие';
    if(r.reason.includes('kerb'))return 'Не подтверждён выход на тротуар';
    if(r.reason.includes('Vehicle outside'))return 'Скутер за пределами выбранной полосы';
    if(r.reason.includes('current limit'))return 'Путь длиннее лимита';
    if(r.reason.includes('connector'))return 'Недостаточно места для поворота';
    return 'План не построен';
  }
  function stage(value){
    const p=stages[Number(value)],grid=$('streetGrid');
    $('streetSource').href='../results/summary-sa-streets-'+p.version+'.json';
    facts($('streetCounts'),[['Построено',p.geometry+' / '+p.total],['Прошли проверку',p.checked+' / '+p.total],
      ['Длина проверенных',num(p.sumMetres/1000,1)+' км'],['Медиана расчёта',num(p.planning.p50,2)+' с']]);
    highlight('streetStage',value);
    grid.replaceChildren();
    for(const item of p.cases){
      const b=make('button',grid,String(item.index).padStart(2,'0'));
      b.value=String(item.index);
      b.className=item.checked?'streetReady':item.connected?'streetGap':'streetNone';
      b.setAttribute('aria-label','Команда '+number(item.index)+'. '+label(item));
    }
    function select(key){
      index=Number(key);highlight('streetGrid',String(index));
      const r=p.cases[index],box=$('streetContext');
      set($('streetRoute'),'Команда '+number(index)+'  /  Старт '+r.plan.pickup+' → Цель '+r.plan.goal);
      set($('streetStatus'),label(r));
      box.replaceChildren();
      function row(t,x){const d=make('div',box);make('span',d,t);make('b',d,x)}
      function length(m){return num(m,1)+' м'}
      row('По прямой от скутера',length(r.plan.distance));
      if(r.connected){
        const c=r.road;
        row('Путь скутера',length(r.metres));
        row('Пешком до и после',length(r.approach)+' + '+length(r.tail));
        row('Расчёт',num(r.planning,2)+' с');
        row('Без видимой осевой',length(c.unknown));
        if(c.unsupported)row('Без опоры колёс',length(c.unsupported));
        if(c.graphOverlap)row('За осью графа',length(c.graphOverlap));
        if(c.axisOverlap)row('За осевой на дороге',length(c.axisOverlap));
        if(c.outerCross)row('Вне выбранного ряда',length(c.outerCross));
        if(c.missingOuter)row('Ряд не подтверждён',length(c.missingOuter));
        if(r.bridgeLinks)row('Звенья моста',r.bridgeLinks);
      }
      const text=r.checked?'План проходит проверку по геометрии. Для оценки управления требуется заезд.':
        r.connected?'Контроллер не запускается. Проблемные участки могут частично совпадать.':'Проверка остановилась до расчёта полного пути.';
      set($('streetNote'),text);
    }
    segment('streetGrid',select);select(String(index));
  }
  segment('streetStage',stage);stage(String(stages.length-1));
}
streetCheck();

function following(){
  const stages=report.metrics.follow;
  if(!stages||!stages.length)return;
  $('follow').hidden=false;
  const current=stages.at(-1),first=stages[0],player=$('followPlayer');
  $('followProof').href='../results/summary-sa-android-follow-'+current.label+'.json';
  const sum=(m,k)=>m.clips.reduce((a,b)=>a+(b.stats[k]||0),0);
  const known=sum(current,'verified'),n=sum(current,'total'),prior=sum(first,'verified');
  facts($('followFacts'),[['Записей',current.clips.length],['Подтверждено',num(known)+' / '+num(n)],
      ['Доля кадров',num(100*known/n,1)+'%'],stages.length>1?['Изменение',num(100*(known-prior)/n,1)+' п. п.']:['Отказов',num(n-known)]]);
  const name=c=>'R'+String(c.id).padStart(2,'0');
  current.clips.forEach((v,i)=>{make('button',$('followClips'),name(v)).value=String(i)});
  let active=[];
  function render(playhead){
    for(const [canvas,clip] of active){
      const ctx=canvas.getContext('2d'),w=canvas.width,h=canvas.height;
      ctx.clearRect(0,0,w,h);
      const project=t=>(t-clip.start)/54*w;
      for(let i=0;i<clip.points.length;i++){
        const [t,pass,relock]=clip.points[i];
        const left=project(Math.max(t-.118,i ? .5*(t+clip.points[i-1][0]):clip.start));
        const right=project(Math.min(t+.118,i<clip.points.length-1 ? .5*(t+clip.points[i+1][0]):t+.118));
        ctx.fillStyle=clip.points[i][4]?tint.wrong:pass?tint.right:tint.unknown;
        ctx.fillRect(Math.floor(left),0,Math.ceil(right)-Math.floor(left),h);
        if(relock){ctx.fillStyle='#192e36';ctx.fillRect(left,0,6,h/3)}
      }
      const x=project(playhead);
      canvas.setAttribute('aria-valuenow',String(Math.round(Math.min(54,Math.max(0,playhead-clip.start))*10)/10));
      if(x>=0&&x<w){ctx.fillStyle='#0c1116';ctx.fillRect(x-4,0,8,h);ctx.fillStyle='white';ctx.fillRect(x-2,0,4,h)}
    }
  }
  function choose(key){
    const c=current.clips[Number(key)];
    active=[];
    player.pause();player.src=c.url;
    function seek(target){
      if(!player.readyState)return;
      player.currentTime=Math.max(c.start,Math.min(target,c.start+54,Number.isFinite(player.duration)?player.duration:Infinity));
      render(player.currentTime);
    }
    $('followOpen').href=c.url;
    set($('followName'),name(c)+' · Android');
    set($('followOffset'),'Проверка с '+num(c.start,2)+' с по '+num(c.start+54,2)+' с исходного ролика. Нажмите на полосу, чтобы перейти к кадру.');
    $('followBars').replaceChildren();
    for(const stage of stages){
      const v=stage.clips[Number(key)],s=v.stats;
      const item=make('article',$('followBars')),row=make('div',item);
      row.className='line';make('strong',row,stage.title);make('b',row,s.verified+' / '+s.total);
      const bar=make('canvas',item);
      bar.width=1536;bar.height=70;
      bar.tabIndex=0;
      bar.setAttribute('role','slider');
      bar.setAttribute('aria-valuemin','0');
      bar.setAttribute('aria-valuemax','54');
      bar.title='Перейти к моменту записи. Стрелки вправо и влево меняют время на секунду.';
      bar.addEventListener('click',e=>{
        const box=bar.getBoundingClientRect();
        seek(c.start+54*(e.clientX-box.left)/box.width);
      });
      bar.addEventListener('keydown',e=>{
        const current=Math.max(c.start,Math.min(c.start+54,player.currentTime));
        const values={Home:c.start,End:c.start+54,ArrowLeft:current-1,ArrowRight:current+1,
          ArrowDown:current-1,ArrowUp:current+1,PageUp:current+5,PageDown:current-5};
        if(!Object.hasOwn(values,e.key))return;
        e.preventDefault();seek(values[e.key]);
      });
      bar.setAttribute('aria-label',stage.title+'. Подтверждено '+s.verified+' из '+s.total+'. Самый длинный промежуток '+num(s.largestGap,2)+' с.');
      make('small',item,'Без подтверждения до '+num(s.largestGap,2)+' с · Медиана '+num(1000*s.seconds.p50)+' мс');
      active.push([bar,v]);
    }
    const a=first.clips[Number(key)],b=c.stats;
    const change=stages.length===1?'':(' Изменение за тот же отрезок '+(b.verified>a.stats.verified?'+':'')+(b.verified-a.stats.verified)+' кадров.');
    set($('followStory'),'Подтверждено '+num(100*b.verified/b.total,1)+'% кадров.'+change+
      (b.blocked?' Крен камеры заблокировал '+num(b.blocked)+' измерений. Они входят в общий итог.':'')+
      (b.recovered?' Верхние отметки показывают повторный поиск направления. Успешных восстановлений '+b.recovered+'.':''));
    render(-1);
  }
  player.addEventListener('loadedmetadata',()=>{
    if(active.length&&player.seekable.length&&player.seekable.end(player.seekable.length-1)>active[0][1].start){
      player.currentTime=active[0][1].start;
    }
  });
  player.addEventListener('timeupdate',()=>render(player.currentTime));
  player.addEventListener('play',()=>$('film').pause());
  $('film').addEventListener('play',()=>player.pause());
  segment('followClips',choose);highlight('followClips','0');choose('0')
}
following();
function showCommands(){
  const {setup,rows}=report.metrics.commands;
  const yes=rows.filter(q=>q.ready!=null);
  const sum=k=>yes.reduce((t,v)=>t+v[k],0);
  facts($('cmdCounts'),[['План до 10 с',yes.filter(v=>v.ready<=10).length+' / '+rows.length],['Длина планов',num(sum('metres')/1000,2)+' км'],['Промежуточных точек',sum('stops')],['Разовая загрузка',num(setup,1)+' с']]);
  set($('cmdMethod'),'Выберите площадку. Время дано от первого кадра обзора. На каждом старте мир запущен заново, карта загружена один раз. В '+num(sum('unknown')/1000,2)+' км планов положение осевой линии не подтверждено разметкой.');
  const seconds=t=>num(t,2)+' с';
  for(const [j,q]of rows.entries()){
    const b=make('button',$('cmdList'));b.value=String(j);
    make('span',b,'Старт '+String(q.site).padStart(2,'0'));
    make('b',b,q.ready?seconds(q.ready):'Отказ');
    if(!q.ready)b.className='blocked';
  }
  function select(key){
    const q=rows[Number(key)],clock=$('cmdClock'),box=$('cmdStory');
    highlight('cmdList',key);
    set($('cmdLight'),'Старт '+q.site+'  /  '+String(q.hour).padStart(2,'0')+':00  /  '+(q.weather===9?'Туман':'Погода '+q.weather));
    clock.replaceChildren();box.replaceChildren();clock.hidden=!q.ready;
    if(!q.ready){
      set($('cmdOutcome'),'Старт не подтверждён');
      make('p',box,'По круговому обзору не удалось надёжно определить место. Расчёт пути не начался.');
      set($('cmdFinish'),'Место нельзя подставлять из сценария. Такой результат учитывается как отказ.');
      return;
    }
    set($('cmdOutcome'),'Путь готов за '+seconds(q.ready));
    const span=Math.max(q.ready,10);
    for(const [title,d]of [['Обзор',q.scan],['Поиск по карте',q.fix-q.scan],['Расчёт и проверка',q.ready-q.fix]]){
      const part=make('div',box);part.className='cmdPart';
      const bar=make('i',clock);bar.style.width=100*d/span+'%';
      const caption=make('span',part);
      make('i',caption).style.background=getComputedStyle(bar).backgroundColor;
      caption.append(title);make('b',part,seconds(d));
    }
    make('p',box,'До скутера '+num(q.approach,1)+' м. На скутере '+num(q.metres/1000,2)+' км через '+q.stops+' точек. После парковки ещё '+num(q.depart,1)+' м пешком.');
    make('p',box,'Поворотов налево '+q.turns.left+', направо '+q.turns.right+'. Без видимой осевой разметки '+num(q.unknown)+' м.');
    set($('cmdFinish'),'Цель в метрах  ·  '+q.goal.map(x=>num(x,2)).join('  /  '));
  }
  segment('cmdList',select);select('0')
}
showCommands();
function showItinerary(){
  const {rows,choices,planned,within}=report.metrics.itineraries;
  const seconds=t=>t==null?'—':num(t,2)+' с', metres=t=>num(t,t>100?0:1)+' м';
  const panel=$('routeTrace');
  function add(tag,attrs){
    const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for(const [k,v]of Object.entries(attrs))node.setAttribute(k,v);
    panel.appendChild(node);
    return node
  }
  function diagram(row){
    panel.replaceChildren();
    panel.setAttribute('aria-label',row.title+'. Достигнуто целей '+row.count+' из '+row.goals.length);
    const all=[...row.plan,...row.travel,...row.goals];
    const x=all.map(p=>p[0]),y=all.map(p=>p[1]),a=Math.min(...x),b=Math.max(...x),c=Math.min(...y),d=Math.max(...y);
    const k=Math.min(546/Math.max(b-a,.1),264/Math.max(d-c,.1));
    const pt=([x,y])=>[320+(x-.5*(a+b))*k,173-(y-.5*(c+d))*k];
    const line=(arr,stroke,width)=>add('polyline',{points:arr.map(p=>pt(p).map(v=>v.toFixed(1)).join(',')).join(' '),
        stroke,fill:'none','stroke-width':width,'stroke-linecap':'round','stroke-linejoin':'round'});
    line(row.plan,'#668094',8);line(row.travel,tint.right,4);
    const [sx,sy]=pt(row.travel[0]);
    add('circle',{cx:sx,cy:sy,r:7,fill:'#fff',stroke:'#0b171c','stroke-width':3});
    set(add('text',{x:Math.min(554,sx+11),y:sy-13,fill:'#e5edf3','font-size':15,'font-weight':600}),'Старт');
    const used=[];
    row.goals.forEach((g,j)=>{
      const [x,y]=pt(g),color=j<row.count?tint.right:tint.unknown;
      add('circle',{cx:x,cy:y,r:5,fill:color,stroke:'#101820','stroke-width':2});
      const places=[[-15,-17],[16,18],[16,-17],[-16,18],[36,0],[-36,0],[0,35],[0,-35]];
      const [dx,dy]=places.find(([u,v])=>used.every(([p,q])=>Math.hypot(p-x-u,q-y-v)>24))||places[0];
      const tx=x+dx,ty=y+dy;
      used.push([tx,ty]);
      add('line',{x1:x,y1:y,x2:tx,y2:ty,stroke:color,'stroke-width':1});
      add('circle',{cx:tx,cy:ty,r:12,fill:'#101820',stroke:color,'stroke-width':1.5});
      set(add('text',{x:tx,y:ty+5,fill:color,'text-anchor':'middle','font-size':15,'font-weight':700}),String(j+1));
    });
    if(!row.arrived){
      const [cx,cy]=pt(row.travel.at(-1));
      add('circle',{cx,cy,r:10,fill:'none',stroke:'#fe8c84','stroke-width':3});
    }
    const length=[.5,1,2,5,10,20,50,100,200,500,1000,2000].filter(v=>v*k<108).at(-1);
    if(length){
      add('path',{d:'M22 319v5h'+length*k+'v-5',stroke:'#95acba','stroke-width':2,fill:'none'});
      set(add('text',{x:22,y:311,fill:'#b2c4cd','font-size':14}),num(length,length<1?1:0)+' м')
    }
  }
  function select(index){
    highlight('routePicks',index);
    const v=rows[Number(index)],el=$('routeSteps');
    diagram(v);
    $('routeSource').href='../results/summary-sa-'+v.name+'.json';
    facts($('routeCounts'),[['Позиция',seconds(v.fix)],['Первый шаг',seconds(v.first)],
        ['Цели с финишем',v.count+' / '+v.goals.length],[v.walk?'Пешком':'На скутере',metres(v.metres)]]);
    set($('routeMode'),v.walk?'Пешком  /  по тротуару':'Пешком  /  скутер  /  пешком');
    const failure={'exit unconfirmed':'После высадки потеряна позиция','seat unconfirmed':'Посадка не подтверждена','lost camera':'Потеря привязки','approach lost camera':'Потеря привязки на подходе'};
    set($('routeResult'),v.arrived?'Достигнута цель':failure[v.reason]||'Движение прервано');
    $('routeResult').style.color=v.arrived?tint.right:tint.unknown;
    el.replaceChildren();
    function item(label,value){const part=make('div',el);make('span',part,label);make('b',part,value)}
    item(v.walk?'Длина плана':'Длина поездки по плану',metres(v.planned));
    if(!v.walk)item('Пешком до и после',metres(v.approach)+' / '+(v.tail==null?'—':metres(v.tail)));
    item('Время движения с паузами',time(v.duration));
    if(v.samples)item(v.walk?'Подтверждения на ходу':'Подтверждения в седле',num(v.good)+' / '+num(v.samples));
    if(v.p95!=null)item('Ошибка позиции, P95',num(v.p95,2)+' м');
    if(v.finish!=null)item('До цели при остановке',num(v.finish,2)+' м');
    let note=v.arrived?'Все точки подтверждены по журналу движка.':'Красный круг отмечает остановку. Оставшаяся часть плана в результат не засчитана.';
    if(v.walk&&!v.strict)note+=' Проверка тротуара не пройдена. Справа '+num(v.right,2)+' м другого покрытия. Пересечений по краям и центру '+v.blocked.join(' / ')+' (слева, центр, справа).';
    if(!v.walk&&v.blank!=null)note+=' Без видимой осевой '+metres(v.blank)+'. По проезжей части пешком '+num(v.road,2)+' м.';
    set($('routeNote'),note)
  }
  for(const [i,v]of rows.entries()){const b=make('button',$('routePicks'),v.title);b.value=String(i)}
  segment('routePicks',select);select('0');
  const foot=choices.find(v=>v.mode==='walk'),seat=choices.find(v=>v.mode==='scooter');
  set($('routeChoice'),'Автовыбор при планировании. Для '+metres(foot.metres)+' выбран пеший путь, для '+num(seat.metres/1000,2)+' км — скутер. Отдельно '+within+' из '+planned+' пеших команд получили план за 10 с. Время дано от первого кадра с загруженной картой. Все поездки выполнены на автономном стенде без трафика.');
}
showItinerary();
