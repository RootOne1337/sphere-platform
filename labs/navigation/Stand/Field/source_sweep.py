"""Select contiguous camera sweeps by pixel motion alone. No archive filenames enter position search."""
from Field.archive import *
from Field.anchors import *
from Field.packed import Packed
from itertools import groupby

def rotations(frames,duration=10.,want=307.):
    # Forbid stitching across cuts, long pauses, a scene change, or a switch in rotation direction.
    windows=[]
    for _,rows in groupby(frames,key=lambda q:q['chain']):
        group=list(rows)
        if len(group)<6:continue
        az=np.asarray([r['yaw']for r in group]);timepoints=np.asarray([r['t']for r in group])
        for i in range(len(group)-5):
            n=int(np.searchsorted(timepoints,timepoints[i]+duration,side='right'))
            if n-i<6:continue
            u=az[i:n]-az[i];j=int(np.argmax(np.abs(u)))
            change=abs(u[j])
            if change<245:continue
            val=np.sign(u[j])*u[:j+1]
            if change>want:
                j=int(np.argmin(abs(val-want)))
                val=val[:j+1]
            span=val[-1];delta=np.diff(val)
            variation=np.sum(abs(delta))-span
            if variation>13:continue
            k=8 if span>=295 else 7
            subset=np.array([np.argmin(abs(val-v))for v in np.linspace(0,span,k)])
            if len(set(subset))!=k:continue
            gaps=np.r_[np.diff(val[subset]),360-span]
            if gaps.max()>105:continue
            quality=abs(span-want)+.15*variation+.26*gaps.std()+.2*(timepoints[i+j]-timepoints[i])
            windows.append((quality,[group[i+q]for q in subset]))
    if windows:return min(windows,key=lambda q:q[0])[1]

def extract(path,request):
    cap=cv2.VideoCapture(str(path),cv2.CAP_FFMPEG)
    try:
        index=0
        out={}
        while index<=max(request):
            if not cap.grab():break
            if index in request:
                ok,im=cap.retrieve()
                if not ok:break
                out[index]=cv2.resize(im,(640,360),interpolation=cv2.INTER_AREA)
                assert abs(cap.get(cv2.CAP_PROP_POS_MSEC)/1000-request[index])<.006
            index+=1
        return out
    finally:cap.release()

def load_case(identifier,seconds):
    j=int(identifier[1:]);path=captures()[j]
    arc=read(RUNS/f'archive-{j:02d}.json')
    req=rotations(arc['selectedFrames'],seconds)
    if not req:return
    got=extract(path,{r['i']:r['t']for r in req})
    return [got[q['i']]for q in req],dict(sha256=arc['sha256'],first=req[0]['t'],end=req[-1]['t'],
         span=scale(abs(req[-1]['yaw']-req[0]['yaw'])),frames=[r['i']for r in req])

def source_test(bank,ids,seconds,tag):
    rows=[]
    for key in ids:
        loaded=load_case(key,seconds)
        if loaded is None:
            rows.append(dict(id=key,error='no_continuous_rotation'))
            print(key,'partial',flush=True)
            continue
        images,info=loaded
        row=dict(id=key,**info);rows.append(row)
        try:
            t=time.perf_counter();sweep=observe(images)
            hits,perf=bank.locate(sweep.images,k=256,calibrated=(sweep.angles,sweep.pitch))
            row.update(hits=list(map(asdict,hits)),heading=np.degrees(sweep.angles).tolist(),pitch=sweep.pitch,
                        seconds=scale(time.perf_counter()-t),attempts=[])
            print(key,'span',info['span'],'pitch',round(sweep.pitch,2),'top',[(np.round(h.eye,1).tolist(),round(h.score,3))for h in hits[:2]],flush=True)
            for hit in hits[:1]:
                scene=new_scene(hit.eye)
                result=verify(scene,hit,sweep);del scene
                row['attempts'].append(result)
                print('  fit',result['accepted'],str(result['seed'])[:120],str(result['checks'][-1])[:100],flush=True)
        except ValueError as ex:
            row.update(error=str(ex))
            print(key,'error',ex,flush=True)
        write(RUNS/(tag+'.json'),rows)
    write(RUNS/(tag+'.json'),rows)
if __name__=='__main__':
    b=Packed()
    ids=sys.argv[1:]or[q['id']for q in read(RUNS/'archive.json')]
    source_test(b,ids,10.,'raw10')
    source_test(b,ids,22.,'raw22')
