"""Supervised diagnosis only. Feed the evaluated camera to the verifier *after* grading.

This module is not imported by the controller. An oracle finding cannot
improve, replace, or delete an earlier benchmark observation.
"""
from Field.sa_global import *
from Field.sa_geometry import level
from Field.sa_separation import confirm,clear_body,competition
from Field.sa_landmarks import verify,evidence
from Field.sa_twins import challenge
from Field.sa_relief import inspect as structure_check,verify as relief

def hypothesis(scene,sw,row,*,calibrated=False,single=False):
    q=prove(scene,sw,row)
    separated(scene,sw,q)
    longitudinal(scene,sw,q)
    repeat_check(scene,sw,q)
    if single:
        from types import SimpleNamespace
        from Field.sa_compact import Compact
        Compact.evidence(SimpleNamespace(scene=scene,metre=SimpleNamespace(sky=True)),sw,q)
    else:
        if q.get('hold')and clear_body(q):confirm(scene,sw,q)
        if not q['accept']:verify(scene,sw,q)
        if not q['accept']:relief(scene,sw,q)
        if calibrated and not q['accept']:
            from Field.sa_contour import verify as contour
            from Field.sa_verge import verify as verge
            contour(scene,sw,q)
            if not q['accept']:verge(scene,sw,q)
        if q['accept']:challenge(scene,sw,q)
    if q['accept']:
        check=q['test']['checks'][-1]
        if not check or check['ratio']<.86 or check['residual']>.40:q.update(accept=False,driveQuality=False)
    return q

def classify(name,tag):
    report=read(NATIVE/f'{name}-{tag}.json')['response']
    if report['accepted']:raise ValueError('Only analyse rejected observations')
    truth=read(NATIVE/f'{name}-truth.json')
    q=next(l for l in truth['skeleton']if l[0]>=0)
    x=q[13:16];h=math.atan2(q[17],q[16])
    def closest(phase):
        rows=[xy(v[phase]['eye'],x)for v in report['attempts'] if abs(angle(v[phase]['heading']-h))<math.radians(7.)]
        return scale(min(rows))if rows else None
    outcome=dict(id=name,attempts=len(report['attempts']),nearest=closest('initial'),best=closest('test'),
        angle=scale(math.degrees(h)),pose=[scale(v)for v in x])
    return np.array([*x,h,0.,0.]),outcome

def run(tag='real96-a',*,calibrated=False,single=False):
    from Field.sa_benchmark import grade
    from collections import Counter
    if single:calibrated=True
    path=RESULTS/f'summary-sa-global-{tag}.json'
    saved=read(path)
    cases=[]
    if calibrated:
        from Field.sa_split_mesh import SplitRays as Renderer
    else:Renderer=WorldRays
    with closing(Renderer(threads=3))as scene:
        for record in saved['trials']:
            if record['accepted']:continue
            name=record['id']
            grade(name,tag)
            point,row=classify(name,tag)
            images,times=packet(name)
            try:sw,cal=raw_sweep(images,times,1)
            except ValueError as ex:
                maxima=[int(im.max())for im in images]
                row.update(stage='black frames' if not max(maxima) else 'camera',reason=str(ex),
                    frames=len(images),peak=max(maxima))
            else:
                q=hypothesis(scene,sw,point,calibrated=calibrated,single=single)
                pose=q['test']
                solved=bool(q['accept']and xy(pose['eye'],point)<.5 and abs(angle(pose['heading']-point[3]))<.045)
                row.update(oracleSolved=solved,decision=q,angles=cal['coverageGap'])
                if solved:
                    if row['nearest']is not None and row['nearest']<1.:stage='refinement'
                    else:stage='retrieval'
                elif q.get('twins'):stage='similar area'
                elif q.get('collision'):stage='occupied'
                elif not q.get('hold'):stage='image agreement'
                else:stage='independent proof'
                row['stage']=stage
                if not solved:
                    original=dict(eye=point[:3].tolist(),heading=float(point[3]),pitch=sw.pitch)
                    row['appearance']=structure_check(scene,sw,original)
                    row['translations']=competition(scene,sw,original)
                    row['objects']=evidence(scene,sw,original)
            cases.append(row)
            print(name,row['stage'],row.get('nearest'),row.get('best'),flush=True)
    stats=dict(Counter(r['stage']for r in cases))
    print(stats)
    return dict(observed=digest(path),stage=stats,cases=cases,method=digest(Path(__file__)),calibrated=calibrated,single=single,
        limits='Observer hints used only after grade. This is diagnostic work on known failures and cannot count toward successful starts.')
if __name__=='__main__':
    import psutil
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    import re,sys
    tag=sys.argv[1]if len(sys.argv)>1 else 'real96-a'
    if not re.fullmatch('[a-z0-9-]+',tag):raise ValueError('Run ID')
    if (RESULTS/f'summary-sa-post-{tag}.json').exists():raise FileExistsError(tag)
    save('sa-post-'+tag,run(tag,calibrated='--calibrated'in sys.argv[2:],single='--single'in sys.argv[2:]))
