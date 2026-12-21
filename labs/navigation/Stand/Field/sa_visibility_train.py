"""Paired calibration of the query image, with unmodified global map descriptors."""
from Field.sa_visibility_data import get,TARGET
from Field.sa_teacher import labels
from Field.sa_learn import Camera,fit,loss
from Field.sa_adapter import simulate,features
from Field import *
import psutil,torch
import torch.nn.functional as F

def angular_competition(y,target):
    # Test the aligned phase against non-adjacent rotations of the exact
    # same block. Also ask it to beat a different location in the mini-batch.
    total=0.
    for j,t in enumerate(target):
        x=y[:,j,:t.shape[-2]]
        x=x-x.mean(2,keepdim=True)
        a=F.normalize(((x[:,:,::2]+x[:,:,1::2])*.5).flatten(1),dim=1)
        b=t[:,0]
        correct=(a*b.flatten(1)).sum(1)
        shifts=torch.stack([(a*torch.roll(b,r,2).flatten(1)).sum(1)for r in (-3,3,7,-11,24,48)],dim=1)
        far=a@b.flatten(1).T
        far=far.masked_fill(torch.eye(len(x),dtype=torch.bool),-8.)
        rival=torch.maximum(shifts.max(1).values,far.max(1).values)
        total+=F.softplus((rival+.18-correct)*14.).mean()/14.
    return total/len(target)

def lighting(rgb,seed):
    # Change the smooth illumination, with separate attenuation near the
    # horizon. No geometry, orientation, packet labels or pixels from a
    # held-out group enter the augmentation.
    rng=np.random.default_rng(seed)
    n=len(rgb)
    def draw(a,b):return rng.uniform(a,b,(n,1,1,1)).astype('f')
    horizon=np.exp(-((np.linspace(0,1,32,dtype='f')-.30)/.18)**2)[None,:,None,None]
    az=np.arange(384,dtype='f')[None,None,:,None]*(math.tau/384.)
    light=draw(.32,1.)+draw(.05,.46)*np.maximum(0.,np.cos(az*draw(2,8).round()+draw(0.,math.tau)))**14
    tau=draw(.04,.62)*(.35+.65*horizon)
    veil=rng.uniform([4.,12.,16.],[29.,48.,55.],(n,1,1,3)).astype('f')
    colour=rng.uniform(.82,1.14,(n,1,1,3)).astype('f')
    return np.clip(np.round(rgb*light*colour*(1.-tau)+tau*veil),0,255).astype('f')

def robust(x,targets,train,hold,steps,seed=23571):
    torch.manual_seed(seed)
    net=Camera()
    opt=torch.optim.AdamW(net.parameters(),lr=.0024,weight_decay=.001)
    history=[];best=-np.inf;t0=time.perf_counter()
    for epoch in range(steps):
        if epoch==int(.76*steps):
            for g in opt.param_groups:g['lr']=.0006
        net.train()
        average=[]
        for ids in train[torch.randperm(len(train))].split(16):
            opt.zero_grad(set_to_none=True)
            index=torch.randint(0,len(x)*2-1,(len(ids),))
            index=torch.clamp(index-len(x)+1,min=0)
            out=net(x[index,ids])
            ref=[a[ids]for a in targets]
            terms=loss(out,ref)
            score=1.-terms.mean()+.35*angular_competition(out,ref)
            score.backward()
            opt.step()
            average.append(terms.detach().numpy())
        net.eval()
        with torch.no_grad():
            y=net(x[0,hold])
            ref=[a[hold]for a in targets]
            terms=loss(y,ref)
            value=float(terms.mean()-.35*angular_competition(y,ref))
            history.append(dict(epoch=epoch+1,train=np.mean(average,0).round(5).tolist(),check=terms.numpy().round(5).tolist(),value=scale(value)))
            if value>best:state=net.export();best=value;at=epoch+1
        if epoch%6==0 or epoch==steps-1:print(epoch+1,scale(time.perf_counter()-t0),history[-1]['check'],at,flush=True)
    return state,at,history

def run(name,steps=42):
    if name not in ('expanded','angular'):raise ValueError(name)
    dst=CACHE/f'camera-{name}-v1.npz'
    if dst.exists():raise FileExistsError(dst)
    rgb,code,keys,keep=get()
    train=torch.from_numpy(np.flatnonzero(keep));test=torch.from_numpy(np.flatnonzero(~keep))
    x=torch.from_numpy(features(rgb))
    y=[torch.from_numpy(a.reshape(len(rgb),2,*a.shape[1:])).float() for a in labels(code.reshape(-1,code.shape[-1]))]
    print('training',name,len(train),len(test),flush=True)
    if name=='expanded':
        state,at,history=fit(x,y,train,test,steps)
    else:
        views=torch.stack([x]+[torch.from_numpy(features(lighting(rgb,seed)))for seed in (3789,4512,1324)])
        state,at,history=robust(views,y,train,test,steps)
    check=Camera()
    check.load_state_dict({f'layers.{i}.{n}':torch.from_numpy(state[k+str(i)]) for i in range(4) for k,n in [('w','weight'),('b','bias')]})
    with torch.no_grad():truth=check(x[test[:6]]).numpy()
    actual=simulate(x[test[:6]].numpy(),state)
    err=float(np.abs(truth-actual).max())
    if not np.allclose(truth,actual,atol=.00008,rtol=.0001):raise ValueError('Inference disagreement')
    np.savez(dst,**state)
    print('saved',name,at,digest(dst),err,flush=True)
    save('sa-visibility-'+name,dict(name=name,method=digest(SOURCE/'sa_visibility_train.py'),data=digest(TARGET),
        sha256=digest(dst),bytes=dst.stat().st_size,inferenceMaxError=err,history=history,best=at,
        train=len(train),validation=len(test),limits='Directional feature correlations on calibration areas. This is not whole-map localization and contains no Android packets.'))

if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    torch.set_num_threads(2)
    run(*sys.argv[1:])
