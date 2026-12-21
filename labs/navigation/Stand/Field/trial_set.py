"""Only RGB packets cross the input boundary. Scout starts and held-out departure points."""
from Field.viswalk import *
from Field.util_inputs import BATCH,put
SETUPS=(('outer-north','day',610),('outer-south','night',611),('dock-0','day',612),('dock-1','fog',613),
        ('dock-3','mobile-slot',923),('dock-4','night',714),('dock-5','day',542),('dock-6','fog',350))

def collect():
    if BATCH.resolve()!=BATCH.absolute():raise RuntimeError('Invalid source')
    BATCH.mkdir(exist_ok=True)
    truth=[];index=[]
    for j,(route,mode,seed)in enumerate(SETUPS):
        trace=np.load(RUNS/(route+'.npz'))['pose']
        starts=[0,int(np.random.default_rng(seed+7).uniform(.2,.82)*len(trace))]
        with viewer() as page:
            for i,k in enumerate(starts):
                body=Pose(trace[k,1:4].tolist(),float(trace[k,4]))
                tilt=float(np.random.default_rng(seed+i).uniform(-.165,-.08))
                weather=mode if not i else ('day' if mode!='day'else 'night')
                row=dict(id=f'D{2*j+i+1:03d}',pos=[*body.xyz[:2],body.xyz[2]+1.55],yaw=body.yaw,
                       pitch=tilt,mode=weather,route=route,index=k)
                p=BATCH/(row['id']+'.json')
                if p.exists():
                    item=read(p)
                    if item['source']!=row or digest(p.with_suffix('.npz'))!=item['digest']:raise ValueError('Different input')
                else:
                    cam=Camera(page,weather,body,tilt)
                    start=time.perf_counter()
                    packets=[cam.packet(-a*math.pi/4)for a in range(8)]
                    item=put(row,packets,cam.reloads[0],scale(time.perf_counter()-start))
                    print(row['id'],route,k,weather,item['size'],flush=True)
                truth.append(row)
                index.append({k:item[k]for k in ('id','size','digest')})
                write(BATCH/'inputs.json',index)
                write(BATCH/'truth.json',truth)
if __name__=='__main__':collect()
