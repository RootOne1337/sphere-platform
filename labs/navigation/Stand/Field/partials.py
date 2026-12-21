"""Additional camera arcs. Never splice cuts or enable motion on a partial test."""
from Field.bundle import *
from Field.archive import captures
from itertools import groupby

def segments(frames,seconds=10.,minimum=96.,maximum=252.):
    windows=[]
    for _,rows in groupby(frames,key=lambda q:q['chain']):
        group=list(rows)
        if len(group)<4:continue
        az=np.asarray([r['yaw']for r in group])
        times=np.asarray([r['t']for r in group])
        for i in range(len(group)-4):
            stop=int(np.searchsorted(times,times[i]+seconds,side='right'))
            if stop-i<4:continue
            u=az[i:stop]-az[i]
            j=int(np.argmax(abs(u)));val=u[:j+1]*np.sign(u[j])
            if not minimum<=val[-1]<=maximum:continue
            excess=np.sum(abs(np.diff(val)))-val[-1]
            if excess>18:continue
            wanted=np.linspace(0,val[-1],11)
            chosen=np.unique([np.argmin(abs(val-a))for a in wanted])
            if len(chosen)<5 or np.max(np.diff(val[chosen]))>62:continue
            duration=times[i+j]-times[i]
            quality=val[-1]-.7*excess-.42*duration-.1*max(np.diff(val[chosen]))
            windows.append((quality,[group[i+k]for k in chosen]))
    selected=[]
    for score,frames in sorted(windows,key=lambda q:-q[0]):
        ids=set(r['i']for r in frames)
        if any(len(ids&old)>.32*len(ids)for _,old in selected):continue
        selected.append((frames,ids))
        if len(selected)==3:break
    return [q[0]for q in selected]

def collect():
    records=[]
    for i,source in enumerate(captures()):
        d=read(RUNS/f'archive-{i:02d}.json')
        row=dict(id=d['id'],sha256=d['sha256'],profile='partial',accepted=False,diagnostic=True)
        records.append(row)
        if rotations(d['selectedFrames'],22.):
            row['status']='complete_window_already_tested'
            continue
        if d['sha256']!=digest(source):raise ValueError('Source changed')
        windows=segments(d['selectedFrames'])
        if not windows:
            row.update(status='not_enough_rotation',arc=scale(max(v['within10']for v in d['windows'])))
            print(i,'short',row['arc'],flush=True)
            continue
        request={v['i']:v['t']for rows in windows for v in rows}
        images=extract(source,request)
        trials=[]
        for frames in windows:
            if not all(q['i']in images for q in frames):continue
            head=np.asarray([q['yaw']for q in frames])
            seq=[images[q['i']]for q in frames]
            start=time.perf_counter()
            trial=dict(request=[[q['i'],q['t']]for q in frames],seconds=scale(frames[-1]['t']-frames[0]['t']),
                       arc=scale(abs(head[-1]-head[0])))
            trials.append(trial)
            try:
                a,b,f,cal=adjust(seq,np.radians(head-head[0]),gap_limit=271.)
                batch,cam,tilt=canonical(seq,a,b,f)
                _,coverage=polar(batch,cam,tilt,360,np.linspace(.45,-.5,35))
                trial.update(calibration=cal,coverage=scale(coverage.mean()),compute=scale(time.perf_counter()-start))
                if coverage.mean()>=.73:break
            except ValueError as ex:trial.update(rejected=str(ex))
        row['trials']=trials
        valid=[t for t in trials if 'coverage'in t]
        if valid:
            best=max(valid,key=lambda t:t['coverage'])
            row.update(selected=trials.index(best),coverage=best['coverage'],status='usable'if best['coverage']>=.73 else 'partial_only')
        else:row['status']='calibration_failed'
        print(i,row['status'],row.get('coverage'),[q.get('rejected',q.get('arc'))for q in trials],flush=True)
    write(RUNS/'arc-partials.json',records)
    return records

def load_sweep(i,row):
    q=row['trials'][row['selected']]
    frames=extract(captures()[i],dict(q['request']))
    batch=[frames[k] for k,t in q['request']]
    cal=q['calibration']
    images,a,tilt=canonical(batch,np.radians(cal['angles']),np.array(cal['pitch']),cal['focal'])
    return observe(images,calibrated=(a,tilt))
def candidates():
    for i,r in enumerate(read(RUNS/'arc-partials.json')):
        if r['status']=='usable':yield r['id'],load_sweep(i,r)

if __name__=='__main__':collect()
