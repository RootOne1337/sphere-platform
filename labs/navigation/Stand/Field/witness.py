"""Re-score the original acceptances and geometric false positives, without modifying their poses."""
from Field.validation import *

def replay(tag,version='g2'):
    forecasts=read(RUNS/f'{version}-{tag}.json')
    cases={r['id']:r['record']for r in forecasts}
    output=RUNS/f'witness-{version}-{tag}.json'
    table=read(output)if output.exists()else[]
    done={q['id']for q in table}
    for key,batch in data(tag):
        if key in done:continue
        row=cases.get(key)
        if not row:continue
        tests=[(j,k) for j,k in enumerate(row.get('attempts',[]))if (k.get('context',{}).get('total')or 0.)>.25]
        if not tests:continue
        try:
            sweep=calibrate(batch,tag)
        except ValueError:continue
        for j,k in tests:
            pose=k['test'];scene=new_scene(pose['eye'])
            c=agreement(scene,pose,sweep)
            del scene
            table.append(dict(id=key,attempt=j,accepted=k['accept'],context=c,eye=pose['eye']))
            print(key,j,k['accept'],c['total'],[(m['pixels'],m['total'],m['confirmed'])for m in c['witnesses'][:3]],flush=True)
        write(output,table)
    return table

if __name__=='__main__':
    for name in sys.argv[1:]or ['departures','real','survey','classic','blind-v2','holdout-v3','retained']:replay(name)
