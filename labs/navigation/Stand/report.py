"""Rebuild the local evidence page from compact captured run metrics."""
from paths_mobile import *
import math,re,statistics
root=BASE/'Tracking'
profiles={'day':'День','night':'Ночь','fog':'Дымка','mobile-slot':'Срез клиента'}
def fmt(x):
 return '—' if x is None else f'{x:.2f}'.replace('.',',')
def load(label):
 r=read(root/(label+'.json'));ev=read(root/(label+'-events.json'))
 assert len(ev)==r['frames'] and not r['errors'] and r['requests']['frame 200']==len(ev)
 assert r['requests'].get('stop 200')==1
 if r['result']=='arrived':assert r['goalErrorM']<=.9
 v=[x['error'][0] for x in ev if x.get('error')]
 r['medianError']=statistics.median(v) if v else None
 r['p95Error']=sorted(v)[math.ceil(.95*len(v))-1] if v else None
 r['overOneMetre']=sum(x>1 for x in v)
 r['link']=label
 return r
def table(runs):
 out='<div class="table"><table><thead><tr><th>Тест</th><th>Первая позиция</th><th>Путь</th><th>До цели</th><th>Ошибка p95</th><th>Оценки / кадры</th><th>Итог</th></tr></thead><tbody>'
 for name,r in runs:
  passed=r['result']=='arrived'
  status={'arrived':'Прибыл','timeout':'Лимит времени','no_motion':'Нет движения'}.get(r['result'],r['result'])
  out+=f"""<tr><td><a href="Stand/Tracking/{r['link']}.json">{name}</a></td><td>{fmt(r['firstExactSec'])} с</td><td>{fmt(r['distance'])} м</td><td>{fmt(r['goalErrorM'])} м</td><td>{fmt(r['p95Error'])} м</td><td>{r['positions']} / {r['frames']}</td><td class="{'ok' if passed else 'warn'}">{status}</td></tr>"""
 return out+'</tbody></table></div>'
def build():
 recent=[(n,load('v4-'+k)) for k,n in profiles.items()]
 control=[(n,load('v3-'+k)) for k,n in profiles.items()]
 long=[('115 с · исходный контраст',load('park85-day'))]
 if (root/'finish-day.json').exists():long.append(('195 с · локальный контраст',load('finish-day')))
 if (root/'adaptive-day.json').exists():long.append(('195 с · выбор по яркости',load('adaptive-day')))
 selected=long[-1][1]
 events=read(root/(selected['link']+'-events.json'))
 track=[];fix=[];timeline=[]
 for item in events:
  t=item['t']
  x,y=item['truth'][:2]
  track.append([round(x,3),round(y,3)])
  if item.get('pose'):fix.append([round(i,3) for i in item['pose']['eye'][:2]])
  timeline.append([round(t,2),track[-1],item.get('error'),item.get('reason')])
 final=[(n,load('confirm-'+k)) for k,n in profiles.items()]
 write(HOME/'control.json',dict(before=dict(control),after=dict(recent),adaptive=dict(final),long=dict(long)))
 page=(BASE/'page.html').read_text(encoding='utf-8')
 page=page.replace('{{FINAL}}',table(final))
 for k,v in {'TRACK':json.dumps(timeline,ensure_ascii=False),'POINTS':json.dumps(fix),'RECENT':table(recent),'CONTROL':table(control),'LONG':table(long),'RANGE':fmt(selected['elapsed']),'MISSES':str(selected['overOneMetre'])}.items():page=page.replace('{{'+k+'}}',v)
 assert '{{' not in page
 (HOME/'report.html').write_text(page,encoding='utf-8')
 print([(n,x['result'],x['distance'],x['goalErrorM'],x['p95Error'],x['overOneMetre']) for n,x in long])
if __name__=='__main__':build()
