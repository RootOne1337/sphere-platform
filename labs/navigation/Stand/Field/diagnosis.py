"""Oracle-only sensitivity study, never imported from a runtime locator.
The oracle answers whether the correct observation CAN pass the verifier.
It cannot measure search success or provide a start to the controller.
"""
from Field.validation import *
from Field.projected_search import partial_scene
from Field.survey_grid import GRID
from scipy.spatial import cKDTree

def assessment(tag='unseen',version='g5'):
    a=labels(tag);r=read(RUNS/f'{version}-{tag}.json')
    if set(a)!={i['id']for i in r}:raise ValueError('Run incomplete')
    d={i['id']:i['record']for i in r}
    s=cKDTree(np.load(GRID)['eyes']);w=cKDTree(np.load(WORLD/'positions.npz')['eyes'])
    checked=[]
    for name,batch in data(tag):
        q=d[name]
        ref=a[name];p=ref['pos']
        if q['accepted']and math.dist(p,q['fix']['eye'])<=.5:continue
        row=dict(id=name,oracleOnly=True,permitMotion=False,mode=ref.get('mode'),group=ref.get('group'))
        row.update(mapDistance=[scale(i.query(p)[0])for i in (w,s)])
        def near(cand):
            return min((dict(dist=scale(math.dist(v['eye'],p)),rank=j+1,angle=scale(abs(angle(v['heading']-ref['yaw']))*180/math.pi))
                for j,v in enumerate(cand)),key=lambda v:v['dist'],default=None)
        row.update(tried=near([v['initial']for v in q.get('attempts',[])]),top=near(q.get('candidates',[])))
        try:
            sweep=calibrate(batch,tag)
            if 'relative'in ref and len(sweep.angles)==len(ref['relative']):
                row.update(calDeg=scale(max(abs(angle(y-x))*180/math.pi for y,x in zip(sweep.angles,ref['relative']))),
                           tiltDeg=scale(abs(sweep.pitch-ref['pitch'])*180/math.pi))
            scene=partial_scene(p)
            h=Hit(-1,p,ref['yaw'],1.)
            exact=agreement(scene,dict(eye=p,heading=ref['yaw'],pitch=ref['pitch']),sweep)
            opt=refine(scene,h,sweep.images,sweep.angles,sweep.pitch)
            last=opt['checks'][-1]
            ctx=agreement(scene,opt,sweep) if last else {}
            can=bool(accepted_model(opt,ctx)and np.linalg.norm(last['shift'][:3])<.045)
            row.update(exact=exact,success=can,opt=opt,ctx=ctx)
            del scene
        except ValueError as ex:row.update(failure=str(ex))
        print(name,row.get('success'),(row.get('tried')or{}).get('dist'),row.get('exact',{}).get('total'),
              row.get('ctx',{}).get('p10'),row.get('failure',''),flush=True)
        checked.append(row)
        write(RUNS/f'oracle-{version}-{tag}.json',checked)

if __name__=='__main__':assessment(*sys.argv[1:])
