"""Read-only inventory of designated Sphere roots. Publish only to a local H: database."""
from paths_mobile import *
import re,sqlite3,datetime as dt,collections,argparse,shutil
ARCHIVES=[Path(s) for s in ('D:/SphereRouteLab','D:/SphereRouteLabArtifacts','H:/SphereRecovery-20261129','H:/SphereRouteLabArtifacts','I:/SphereRouteLab','J:/SphereRouteLab','J:/sphere-reconcile-20261129','J:/SphereRecovery-20261129')]
DB=TEMP/'catalog.sqlite'
PRIVATE=re.compile(r'(?i)credential|private|secret|password|token|keychain|cookie|login|account|\.env|\.ssh|apikey|auth[._-]|sessionstorage|profile[-_]|tuna|\.pem$')
SKIP={'.git','.svn','__pycache__','.venv','node_modules','site-packages','vendor','venv','.gradle','.idea','browser','runtime','cache2'}
WORDS=[
 ('завал крен накрен падени упал опрокин','roll tilt fallen sideways'),
 ('чёрн черн пустой пустые погас','black blank blackout exposure'),
 ('потер отвал оборвал прервал пропус удержан восстанов пропал разрыв','lost gap relock reacquisition interruption recovery'),
 ('возврат обратн назад повторн','return inbound repeat revisit'),
 ('игр блэк блэкр блэк раш blackrush','game blackrussia black-russia client android'),
 ('скутер мопед моторол мотоцикл скут водител','scooter moped bike rider ride'),
 ('езда езди ехал ехать поех проех заезд поездк проезд веден едет ехав','ride drive trip driving travel'),
 ('мост эстакад настил путепровод','bridge deck span crossing'),
 ('подъём подъем спуск крутиз уклон склон горку ускорен замедлен','uphill downhill climb descent grade acceleration coast slope'),
 ('обочин кювет краеш краю край края','verge shoulder roadside curb edge'),
 ('калибров корректиров искаж дисторси оптик фокусн оптическ','calibration focal optics lens distortion'),
 ('контур горизонт силуэт очертан','contour silhouette skyline horizon'),
 ('отклон снос погреш смещ','deviation pose error shift drift displacement'),
 ('слеп незнаком неизвестн покрыти','blind unseen holdout coverage'),
 ('полос ряд осев правосторон размет перестро','lane paint markings centreline carriageway'),
 ('припарков парков высад слез посад пересад бордюр тротуар','sidewalk pavement mount parking transfer seat kerb dismount'),
 ('рывк рывок кача качну дрыг дерг дёрг рулен руля раскач плав колеб','smooth steering oscillation comfort yaw damping jitter response'),
 ('андроид андройд эмулят клиент апк','android emulator mobile apk client'),
 ('шаг ходьб пеш пешеход','walk pedestrian foot sidewalk pavement'),
 ('отказ отказал промах перепут верно точност ошибк','error reliability accuracy ambiguous mistake rejected'),
 ('темнот свет яркост освещ прожектор солнц','light illumination brightness luminance weather'),
 ('локализ местополож координат позици позиция поиск геолокац распозна определен','localiz location pose position fix acquisition retrieval'),
 ('фасад крыш этаж дом здан постройк','roof building facade model'),
 ('дальност прорисов видим лод','lod distance rendering clipping'),
 ('показател замер измерен секунд задержк скорост времен','measurement speed latency time elapsed'),
 ('поворот разворот','turn steering corner yaw rotation'),
 ('обзор панорам кругов окружен ракурс','ring sweep panorama heading azimuth view'),
 ('туман погод ноч темно','fog haze weather night dark'),
 ('больниц клиник','k03 clinic hospital'),('кремл','k01 kremlin'),('рынок рынк','k08 market'),
 ('маршрут пут дорог переход остановк движен ходьб пеш','walk itinerary route crossing path drive sidewalk'),
 ('ошиб отказ провал сбо ложн','error timeout reject fail false regression'),
 ('памят диск хранен очист архив удален','retention inventory cleanup storage archive disk'),
 ('рельеф горы горк выступ','terrain horizon lod'),
 ('карта карты сетк ориентир','map grid atlas landmark scene'),
 ('камер кадр видео запись запис','capture camera footage frame replay video'),
 ('эксперимент тест отчёт отчет результат','experiment test report result benchmark summary')]
def label(path):
 s=str(path).lower().replace('\\','/')
 ext=path.suffix.lower()
 if '/records/' in s or ext in {'.md','.rst','.py','.cs','.kt','.sql','.cpp','.ts','.tsx','.ps1','.cmd','.yaml','.yml','.mjs'}:return 'P1','decision' if '/records/' in s else 'source'
 if ext in {'.mp4','.webm','.zip','.mov','.avi','.7z','.rar','.tar','.mkv','.gz','.vhdx','.apk'}:return 'P1','original'
 if ext in {'.db','.sqlite','.npy','.npz','.obj','.pth','.onnx','.glb','.bin','.idx','.dff','.txd','.data','.img'}:return 'P1','map'
 if ext in {'.txt','.html','.pdf','.rtf','.docx','.xlsx'} or 'summary' in path.name.lower():return 'P2','report'
 if ext in ('.csv','.tsv','.json','.jsonl','.parquet'):return 'P3','metrics'
 if ext in {'.log','.tmp','.pyc','.bak'}:return 'P5','temporary'
 if ext in {'.jpg','.jpeg','.png','.webp'} and any(x in s for x in ('preview','thumb','render','cache','screenshot')):return 'P4','preview'
 return 'P1','unclassified'
def allowed(path):
 return not path.is_symlink() and not path.is_junction() and not (path.stat(follow_symlinks=False).st_file_attributes&1024)
def files(root,stats):
 pending=[root]
 while pending:
  d=pending.pop()
  try:
   if not allowed(d):stats['excluded']+=1;continue
   with os.scandir(d) as entries:
    for e in entries:
     try:
      if e.name.lower() in SKIP or PRIVATE.search(e.name):stats['excluded']+=1;continue
      st=e.stat(follow_symlinks=False)
      if st.st_file_attributes&1024:stats['excluded']+=1;continue
      if e.is_dir(follow_symlinks=False):pending.append(Path(e.path))
      elif e.is_file(follow_symlinks=False):yield Path(e.path),st
     except OSError:stats['denied']+=1
  except OSError:stats['denied']+=1
def make():
 if shutil.disk_usage(HOME).free<16*2**30:raise RuntimeError('Free space guard')
 stage=TEMP/'catalog-building.sqlite'
 if stage.exists():raise RuntimeError('Unfinished staging file')
 db=sqlite3.connect(stage)
 db.executescript("""pragma temp_store=memory; pragma cache_size=-32000; pragma max_page_count=98304;
 create table docs(id text primary key, path text, date text, priority text, phase text, bytes integer);
 create virtual table words using fts5(title,folder,body, tokenize='unicode61 remove_diacritics 2');
 create table inventory(root text, priority text, phase text, files integer, bytes integer);""")
 stats=collections.Counter();vol=collections.defaultdict(lambda:[0,0]);total=0
 roots=ARCHIVES+[HOME/'records',HOME/'results',HOME/'reports',BASE]
 for root in roots:
  for path,stat in files(root,stats):
   if path.drive.upper() not in ('H:','D:','I:','J:'):raise ValueError('Root guard')
   pr,phase=label(path);n=stat.st_size
   v=vol[(str(root),pr,phase)];v[0]+=1;v[1]+=n
   stats['files']+=1;stats['bytes']+=n
   if path.suffix.lower() not in ('.md','.rst','.txt','.html','.json','.jsonl','.csv','.pdf','.docx','.tsv','.py','.log','.ps1','.cmd','.mjs','.toml','.yml','.yaml'):continue
   if stats['indexed']>=250000:stats['overflow']+=1;continue
   local=path.is_relative_to(HOME)
   ident=hashlib.sha256(path.as_posix().casefold().encode()).hexdigest()[:16]
   try:stamp=dt.datetime.fromtimestamp(stat.st_mtime).astimezone().date().isoformat()
   except (ValueError,OSError,OverflowError):
    stamp='0000-00-00';stats['badDates']+=1
   body=''
   if n<=524288 and (path.suffix.lower() in ('.md','.rst') or (local and phase=='report' and path.suffix=='.json')):
    try:
     with path.open('rb') as f:sample=f.read(24576 if local else 6144)
     body=' '.join(s for s in sample.decode('utf-8','ignore').splitlines() if not PRIVATE.search(s) and not re.search(r'(?i)bearer|(?:[A-Za-z0-9+/=_-]){32,}|https?://\S+\?',s))
     body=' '.join(re.findall(r'[\w-]{2,36}',body))[:12000 if local else 3000]
     if body:stats['excerpts']+=1
    except OSError:stats['denied']+=1
   row=db.execute('insert into docs values(?,?,?,?,?,?)',(ident,str(path),stamp,pr,phase,n))
   db.execute('insert into words(rowid,title,folder,body) values(?,?,?,?)',(row.lastrowid,path.stem,str(path.parent),body))
   stats['indexed']+=1
   if stats['indexed']%3000==0:db.commit()
  print(root,stats['files'],stats['indexed'],flush=True)
 db.executemany('insert into inventory values(?,?,?,?,?)',[(*k,*v) for k,v in vol.items()])
 db.commit()
 assert db.execute('pragma quick_check').fetchone()==('ok',)
 assert db.execute('select count(*) from words').fetchone()[0]==stats['indexed']
 db.close()
 stage.replace(DB)
 stats['dbBytes']=DB.stat().st_size
 write(HOME/'results/summary-inventory.json',dict(at=dt.datetime.now().astimezone().isoformat(),stats=stats,groups=[dict(root=k[0],priority=k[1],phase=k[2],files=v[0],bytes=v[1]) for k,v in sorted(vol.items())]))
 print(stats,flush=True)
def refresh_local():
 # Refresh current experiments within one transaction. The archive scan stays a dated snapshot.
 if not DB.exists():raise FileNotFoundError(DB)
 db=sqlite3.connect(DB)
 stats=collections.Counter()
 with db:
  items=[HOME/'README.md']
  for folder in (HOME/'records',HOME/'results',HOME/'reports',BASE):
   items.extend(p for p,_ in files(folder,stats) if p.suffix.lower() in {'.py','.md','.html','.json','.cmd'})
  for path in items:
   if not allowed(path) or not path.resolve().is_relative_to(HOME):raise RuntimeError('Local root guard')
   pr,phase=label(path);st=path.stat()
   ident=hashlib.sha256(path.as_posix().casefold().encode()).hexdigest()[:16]
   stamp=dt.datetime.fromtimestamp(st.st_mtime).astimezone().date().isoformat()
   old=db.execute('select rowid from docs where id=?',(ident,)).fetchone()
   if old:
    db.execute('delete from words where rowid=?',old);db.execute('delete from docs where rowid=?',old)
   body=''
   if path.suffix=='.md' or (path.suffix=='.json' and path.name.startswith('summary-')):
    with path.open('rb') as f:sample=f.read(24576).decode('utf-8','ignore')
    body=' '.join(s for s in sample.splitlines() if not PRIVATE.search(s) and not re.search(r'(?i)bearer|[A-Za-z0-9+/=_-]{32,}|https?://\\S+\\?',s))[:12000]
   row=db.execute('insert into docs values(?,?,?,?,?,?)',(ident,str(path),stamp,pr,phase,st.st_size))
   title=path.stem
   if phase=='decision' and body.startswith('# '):title+=' '+body.split('  ',1)[0][:150]
   db.execute('insert into words(rowid,title,folder,body) values(?,?,?,?)',(row.lastrowid,title,str(path.parent),body))
  print('Indexed',db.execute('select count(*) from docs').fetchone()[0])
 db.close()
def query(q,priority=None,phase=None,since=None,limit=12,*,notes=None):
 db=sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True)
 try:
  parts=[];preferred=set()
  for word in re.findall(r'[^\W_]+',q.lower(),re.UNICODE)[:12]:
   if word in ('на','мы','по','что','где','как','был','была','были','при','для','из','под','мне','найди','про','это','в','и','у','с','во','все','всё','было','почему','когда','который','там','этом','какие','покажи','нас','наш','о','ли','со','после','до','не'):continue
   terms=[word];direct=word
   for ru,en in WORDS:
    matches=[p for p in ru.split() if word.startswith(p)]
    if matches:
     terms.extend(en.split()+ru.split())
     direct=max(matches,key=len)
     break
   if len(direct)>=4:preferred.add(direct)
   group='('+' OR '.join('"'+t+'"*' for t in sorted(set(terms)))+')'
   if group not in parts:parts.append(group)
  fields=[(k,v) for k,v in [('priority=?',priority),('phase=?',phase),('date>=?',since)] if v]
  where=''.join(' AND d.'+k for k,_ in fields)
  values=[v for _,v in fields]
  if not parts:return db.execute('select * from docs d where true'+where+' order by date desc limit ?',values+[limit]).fetchall()
  if re.fullmatch('[a-fA-F0-9]{16}',q):return db.execute('select * from docs where id=?'+where.replace('d.',''),[q.lower()]+values).fetchall()
  def ranked(expr):
   # Query expansion improves recall, but several near-synonyms in the body
   # of a long record can eclipse the actual subject in another heading.
   # Re-rank only the bounded shortlist, favouring the user's own stems.
   rows=db.execute("select d.*,words.title,bm25(words,9,1,3)*(case when d.phase='decision' then 4 else 1 end) as relevance from words join docs d on words.rowid=d.rowid where words match ?"+where+" order by relevance, d.date desc, d.id limit ?",[expr]+values+[max(limit,48)]).fetchall()
   def priority_score(row):
    head=re.findall(r'[^\W_]+',row[-2].lower(),re.UNICODE)
    hits=sum(any(w.startswith(t) for w in head) for t in preferred)
    return row[-1]*(1.+.62*hits)
   return [row[:-2]for row in sorted(rows,key=priority_score)[:limit]]
  data=ranked(' AND '.join(parts))
  if data:return data
  # Allow one missing term in a natural-language request, preserving exact
  # document ids, numbers and explicit metadata filters.
  if 3<=len(parts)<=6 and not re.search(r'\d',q):
   choices=['('+' AND '.join(parts[:i]+parts[i+1:])+')'for i in range(len(parts))]
   suggestions=ranked(' OR '.join(choices))
   if suggestions and notes is not None:notes.append('Точного совпадения нет. Показаны результаты без одного из слов запроса.')
   return suggestions
  return []
 finally:db.close()
if __name__=='__main__':
 p=argparse.ArgumentParser()
 p.add_argument('--build',action='store_true');p.add_argument('--priority');p.add_argument('--phase');p.add_argument('--since')
 p.add_argument('--refresh',action='store_true')
 p.add_argument('text',nargs='*')
 a=p.parse_args()
 if a.build:make();refresh_local()
 elif a.refresh:refresh_local()
 else:
  if not DB.exists():make();refresh_local()
  q=' '.join(a.text)
  while True:
   term=q or input('Поиск по Sphere (Enter для выхода) > ').strip()
   if not term:break
   notes=[]
   rows=query(term,a.priority,a.phase,a.since,notes=notes)
   for note in notes:print(note)
   if not rows:print('Нет совпадений')
   for ident,path,date,pr,phase,size in rows:print(date,pr,phase,ident,'\n ',path)
   if q:break
