"""Paired test of a discontinuity at the edge of the valid range.
Only the filter mask changes. Candidate position and image labels remain fixed.
"""
from Field.validation import *

def compare(version,tag,target=None):
    rows={r['id']:r['record']for r in read(RUNS/f'{version}-{tag}.json')}
    summary=[]
    for key,batch in data(tag):
        if (target and key not in target)or key not in rows:continue
        row=rows[key];tests=[t for t in row.get('attempts',[])if (t['context'].get('total')or 0.)>.215]
        if not tests:continue
        sweep=calibrate(batch,tag)
        for t in tests:
            pose=t['test']
            scene=new_scene(pose['eye'])
            a=agreement(scene,pose,sweep,masked=False)
            b=agreement(scene,pose,sweep,masked=True)
            del scene
            accepted=[accepted_model(pose,o)for o in (a,b)]
            summary.append(dict(id=key,before=a,after=b,old=t['accept'],eye=pose['eye'],accepted=accepted))
            print(tag,key,accepted,a['total'],b['total'],a['witnesses'][1]['total'],b['witnesses'][1]['total'],
                  b['witnesses'][1]['confirmed'],b['p10'],flush=True)
    write(CACHE/f'mask-{version}-{tag}.json',summary)
    return summary
if __name__=='__main__':
    compare('g3','classic',{'W15','W17','W28','W31','W32','W35'})
    compare('g2','departures',{'D001','D002','D015'})
    compare('g2','survey',{'S041','S057','S058','S059','S060'})
    compare('g2','real')
    compare('g2','blind-v2',{'W11','W15','W16','W17','W18'})
