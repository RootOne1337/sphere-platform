"""Compare intervals on the very same images, without any injected position reset."""
from Field.sa_shuttle import *
from Field import sa_approach
from Field.sa_session import NATIVE
import psutil


def compare(name,tag):
    pc=psutil.Process()
    pc.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    pc.cpu_affinity(pc.cpu_affinity()[-4:])
    cv2.setNumThreads(1)
    sa_approach.preload()
    d=read(NATIVE/f'{name}-sample.json')
    a=Arc(d['path'])
    src=NATIVE/f'{name}-sample.npz'
    with np.load(src,allow_pickle=False)as f:
        images=[cv2.imdecode(f['v%d'%j],1) for j in range(len(d['stamps']))]
    batch={}
    with closing(local(a,threads=3))as scene:
        for mode in ['host','media']:
            v=Rider(scene,np.array(a.p[0])-.16*bearing(a.heading(0.,2.))+[0.,0.,1.5],a.heading(0.,2.))
            v.strips=sa_approach
            rows=[]
            for i,((t,keys),im)in enumerate(zip(d['ticks'],images,strict=True)):
                tm=None if mode=='host'else d['stamps'][i]['media']
                v.update(forward(im,1,True),t,set(keys),(im,OPTICS[1][0]),media=tm)
                rows.append(dict(v.last))
                if v.fail>=5:break
            batch[mode]=rows
    s=read(NATIVE/f'{name}-observer.json')['skeleton']
    answer={}
    for mode,rows in batch.items():
        r=evaluate(rows,s)
        r.update(misses=[q['t']for q in rows if q['fail']],remaining=len(images)-len(rows))
        answer[mode]=r
        print(mode,r['valid'],r['samples'],r['longestMiss'],r.get('error',{}).get('p95'),flush=True)
    save('sa-interval-replay-'+tag,dict(input=digest(src),frames=len(images),results=answer,
        source={n:digest(SOURCE/(n+'.py'))for n in ('sa_sensor','sa_bike','sa_approach')},
        limits='Known parking site, original accelerator schedule. A timing ablation only. Frame count can vary slightly with processing budget.'))


if __name__=='__main__':compare(*sys.argv[1:])
