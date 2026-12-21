"""Paired regression on the three clips where the low-light tracking limit was reached."""
from Field.sa_shuttle import *
from Field import sa_turn_flow,sa_road_flow
from Field.sa_vision import sensor_gray,expose,gray
import psutil


def compare(clip,rows,keys,methods,truth,tag):
    a=rows[0]
    eye=np.array(a['eye'])
    line=Arc([eye.tolist(),(eye+15*bearing(a['yaw'])).tolist()])
    def image(t):
        k=np.argmin(abs(clip['times']-t))
        assert abs(clip['times'][k]-t)<.11
        return cv2.imdecode(clip[f'v{k}'],1)
    frames=[image(q['t']) for q in rows]
    results=[]
    with closing(local(line,threads=3))as scene:
        for method in methods:
            a0=Rider(scene,eye,a['yaw'])
            a0.strips=method
            a0.speed=a['speed']
            a0.rot=a['turn']
            a0.slope=a['slope']
            a0.time=a0.qtime=a['t']
            a0.prev=sensor_gray(forward(frames[0],1,True))
            a0.raw=expose(cv2.resize(gray(frames[0]),(480,270),interpolation=cv2.INTER_AREA)[:180])
            a0.prefer_wide=a['periphery']
            stream=iter(keys)
            event=next(stream,None)
            held=set()
            out=[]
            for row,frame in zip(rows[1:],frames[1:],strict=True):
                t=row['t']
                while event and event[0]<=t:
                    if event[2]:held.add(event[1])
                    else:held.discard(event[1])
                    event=next(stream,None)
                a0.update(forward(frame,1,True),t,held,(frame,OPTICS[1][0]))
                out.append(a0.last)
            detail=evaluate(out,truth)
            detail.update(mode=method.__name__,window=tag,anchor=a['t'],end=out[-1]['t'],
                bends=sum('bend'in q for q in out),lost=[q['t']for q in out if not q['accepted']])
            results.append(detail)
            print(tag,method.__name__,detail['valid'],len(out),detail['bends'],detail['lost'],detail.get('error',{}).get('max'),flush=True)
    return results


def main():
    pr=psutil.Process()
    pr.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    pr.cpu_affinity(pr.cpu_affinity()[-5:])
    cv2.setNumThreads(1)
    sa_turn_flow.preload()
    name='delivery-midnight'
    source=NATIVE/f'{name}.json'
    d=read(source)
    model=[sa_road_flow,sa_turn_flow]
    scores=[]
    crop=CACHE/'night-moves.npz'
    with np.load(crop,allow_pickle=False)as data:
        for i,q in enumerate(d['rows']):
            if q['fail']!=5:continue
            anchors=[k for k in range(i) if d['rows'][k]['t']<q['t']-1.42 and d['rows'][k]['accepted']]
            j=anchors[-1]
            scores.extend(compare(data,d['rows'][j:i+1],d['keys'],model,d['skeleton'],i))
    save('sa-turn-replay-'+sys.argv[1],dict(scope='Compressed images sampled at original timestamps. Initial visual pose and keys. No control or global pose credit.',
           source=digest(source),frames=digest(crop),methods={m:digest(SOURCE/(m+'.py')) for m in ['sa_bike','sa_road_flow','sa_turn_flow']},scores=scores))


if __name__=='__main__':main()
