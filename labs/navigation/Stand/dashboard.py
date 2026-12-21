"""Generate a small local viewer without serving logs or opening remote URLs."""
from review import *
def build():
 doc=summarize()
 rows={}
 for key in ('cold','global','sectors','consensus'):
  rows[key]=[{k:v for k,v in row.items() if k in ('id','seconds','capture','accepted','correct','err','error','reason','angle','nearest')} for row in read(RES/f'summary-{key}.json')['rows']]
 tracks={}
 for p in sorted(RES.glob('summary-cycle-*.json')):
  r=read(p)
  tracks[p.stem[14:]]=[[round(z['truth'][0],2),round(z['truth'][1],2),round(z['t'],2),z['error'][0]] for z in r['trace']]
 info=dict(summary=doc,rows=rows,tracks=tracks)
 template=(BASE/'overview.html').read_text('utf-8')
 html=template.replace('/*SNAPSHOT*/',json.dumps(info,ensure_ascii=False,separators=(',',':')).replace('</','<\\/'))
 (HOME/'reports/overview.html').write_text(html,encoding='utf-8',newline='\n')
if __name__=='__main__':build()
