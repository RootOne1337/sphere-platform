"""One measured recovery for interrupted captures. All original failures stay failures."""
from Field import *
from Field.sa_frontier import source,design,BATCHES
from Field.sa_regions import capture_all,camera_only,NATIVE
from Field.sa_regions_retry import Watch

class AfterTurn(Watch):
    def __init__(self,page):
        super().__init__(page)
        # Allow world objects behind the camera to load. Do not retain, feed
        # or grade any pixels from this additional turn. The regular timed
        # capture follows from scratch. This is diagnostic only.
        page.keyboard.press('F7',delay=49)
        page.wait_for_timeout(5460)

def finish(group):
    design(group)
    missing=[]
    for block in range(4):
        path=source(group,block)
        manifest=path.with_name(path.stem+'-packets.json')
        if manifest.exists():continue
        capture_all(spec=path,cam_class=Watch)
        if manifest.exists():continue
        spec=read(path)
        issues=read(RUNS/(spec['tag']+'-capture-issues.json'))
        for job in spec['plan']:
            key=job['id']
            if (NATIVE/f'{key}-truth.json').exists():continue
            if (NATIVE/f'{key}-ring.npz').exists():raise ValueError('Interrupted packet file')
            declines=[r for r in issues if r['id']==key]
            if len(declines)!=2:raise ValueError('Unexpected trial count')
            audit=RESULTS/f'summary-sa-stalled-{key}.json'
            if audit.exists():
                missing.append(key)
                continue
            row=dict(key=key,manifest=digest(path),interrupted=declines,additionalWait=5.46,
                limits='Previously interrupted. Additional initial turn for streaming only. Excluded from first-pass hits in all cases.')
            tic=time.perf_counter()
            try:camera_only(job,AfterTurn)
            except (TimeoutError,ValueError)as exc:
                missing.append(key)
                row.update(complete=False,reason=str(exc)[:180])
            else:row.update(complete=True,packet=digest(NATIVE/f'{key}-ring.npz'))
            row['wall']=scale(time.perf_counter()-tic)
            write(audit,row)
            print('DIAGNOSTIC',key,row['complete'],row['wall'],flush=True)
        capture_all(0,0,spec=path,cam_class=Watch)
    if missing:raise ValueError('Incomplete captures after diagnostic '+str(missing))

if __name__=='__main__':finish(sys.argv[1])
