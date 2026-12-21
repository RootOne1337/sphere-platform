"""Paired alignment on the first retrieved proposal of failed cold starts.
An offline error diagnosis, not a stand-alone blind evaluation.
"""
from Field.validation import *
from Field.projected_search import partial_scene,prove

def check(tag='unseen'):
    db={r['id']:r['record']for r in read(RUNS/f'g5-{tag}.json')}
    results=[]
    for name,images in data(tag):
        record=db[name]
        if record['accepted']or not record.get('attempts'):continue
        attempt=record['attempts'][0]
        if (attempt['test'].get('projection',{}).get('correlation')or 0.)<.30:continue
        sweep=calibrate(images,tag)
        h=Hit(**attempt['initial'])
        scene=partial_scene(h.eye)
        trial,area,ok=prove(scene,h,sweep,allow_sift=True,floating=True)
        del scene
        results.append(dict(id=name,trial=trial,context=area,accept=ok))
        print(name,ok,attempt['test']['projection'].get('correlation'),trial['projection'].get('correlation'),
              (trial['checks'][-1]or{}).get('ratio'),area.get('total'),flush=True)
    truth=labels(tag)
    for row in results:
        if row['accept']:row.update(error=scale(math.dist(truth[row['id']]['pos'],row['trial']['eye'])))
    write(RUNS/f'height-{tag}.json',results)
if __name__=='__main__':check(*sys.argv[1:])
