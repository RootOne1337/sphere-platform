"""Recheck refused hypotheses, controlled perturbations and historical false neighbourhoods."""
from Field import *
from Field.sa_geometry import independent_test
from Field.sa_landmarks import evidence
from Field.sa_contour import verify,stable
from Field.sa_wide import raw_sweep
from Field.sa_sweep import packet,NATIVE
from Field.sa_twins import challenge
from Field.sa_split_mesh import closing,SplitRays
from Field.sa_separation import clear_body
from Field.sa_solids import volumes
import psutil,cv2

def score(scene,sw,cand):
    verify(scene,sw,cand)
    if cand['accept']:challenge(scene,sw,cand)
    return bool(cand['accept'])

def displaced(scene,sw,cand):
    out=[]
    p=cand['test']
    for off in (.85,2.4,4.65,8.63):
        for r in (0.,math.pi/2):
            h=p['heading']+r
            vec=np.array([math.cos(h),math.sin(h),0.])
            alt=dict(p,eye=np.array(p['eye'])+off*vec)
            hld=independent_test(scene,sw,alt)
            good=bool(hld and stable(hld['check']))
            trial=dict(test=alt,hold=hld,accept=False,context=cand['context'])
            if good:trial['objects']=evidence(scene,sw,alt)
            out.append(dict(step=off,transverse=bool(r),stable=good,accepted=good and score(scene,sw,trial)))
    return out

def run(tag,versions):
    direct=[];shifted=[];tested=0;eligible=0
    with closing(SplitRays(threads=3))as scene:
        volumes()
        for version in versions:
            for case in read(RESULTS/f'summary-sa-global-{version}.json')['trials']:
                name=case['id']
                res=read(NATIVE/f'{name}-{version}.json')['response']
                tested+=len(res['attempts'])
                choices=[q for q in res['attempts'] if not q['accept']and q.get('hold')and q.get('objects')and not q.get('twins')]
                if not choices:continue
                sw,_=raw_sweep(*packet(name),1)
                for q in choices:
                    eligible+=1
                    started=time.perf_counter()
                    ok=score(scene,sw,q)
                    if not q.get('contours'):continue
                    elapsed=scale(time.perf_counter()-started)
                    # Compare to the withheld observer only after taking the decision.
                    tr=next(x for x in read(NATIVE/f'{name}-truth.json')['skeleton']if x[0]>=0)
                    d=scale(xy(tr[13:16],q['test']['eye']))
                    a=scale(math.degrees(abs(angle(q['test']['heading']-math.atan2(tr[17],tr[16])))))
                    row=dict(version=version,id=name,accepted=ok,seconds=elapsed,metres=d,deg=a,evidence=q['contours'])
                    direct.append(row)
                    if ok and not any(r['id']==name for r in shifted):
                        shifted.extend(dict(id=name,**x)for x in displaced(scene,sw,q))
                    print(name,ok,d,a,len(shifted),flush=True)
    bad=sum(q['accepted']and(q['metres']>.50 or q['deg']>3.)for q in direct)
    false=sum(r['accepted']for r in shifted)
    unique=sorted({q['id']for q in direct if q['accepted']})
    save('sa-contour-replay-'+tag,dict(considered=tested,eligible=eligible,accepted=unique,bad=bad,
         trials=direct,displaced=shifted,negative=len(shifted),false=false,scope='Historical answers and explicit controls, not additional blind starts.'))
    print('contour replay',tested,eligible,len(unique),bad,len(shifted),false,flush=True)
    if false or bad:raise AssertionError('Do not enable this verification')
if __name__=='__main__':
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    run(sys.argv[1],sys.argv[2:])
