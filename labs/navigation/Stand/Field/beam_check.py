"""Paired experiment. Keep exactly the same proposals and input while varying beam width."""
from Field.terrain import Ridge
from Field.parallax import Reproject,pool
from Field.stereo import partial_scene,Hit,verify_close
from Field.validation import calibrate,labels
from Field.util_inputs import packets
from Field import *

def compare():
    tag='unseen';name='U011'
    sweep=calibrate(next(packets(RUNS/tag,[name]))[1],tag)
    solver=Reproject(*[np.load(WORLD/f'world-{s}.npy',mmap_mode='r')for s in ('rgb565','depth-cm')])
    inputs=CACHE/f'color-{tag}-{name}.npz'
    proposals=pool(np.load(inputs),130)
    results=[]
    for beam in ((112,40,40),Ridge.beam):
        stages,ts=solver.solve(proposals,sweep,extra=True,beam=beam)
        best=stages[-1][0]
        hypothesis=Hit(int(best[5]),best[:3].tolist(),angle(float(best[3])),float(best[4]))
        scene=partial_scene(hypothesis.eye)
        test,context,accepted=verify_close(scene,hypothesis,sweep)
        del scene
        # Labels used below for scoring only, when the association is already decided.
        t=labels(tag)[name]
        def nearest_rank(y):
            d=np.linalg.norm(y[:,:3]-t['pos'],axis=1)
            a=abs((y[:,3]-t['yaw']+math.pi)%math.tau-math.pi)
            z=np.flatnonzero((d<5)&(a<.2))
            return None if len(z)==0 else int(z[0]+1)
        row=dict(beam=beam,rows=[len(a)for a in stages],rank=[nearest_rank(a)for a in stages],
                 first=scale(math.dist(best[:3],t['pos'])),accepted=accepted,timings=ts)
        if accepted:row['distance']=scale(math.dist(test['eye'],t['pos']))
        print(row,flush=True)
        results.append(row)
    save('beam',dict(test=tag,id=name,pool=len(proposals),source=digest(inputs),results=results))
if __name__=='__main__':compare()
