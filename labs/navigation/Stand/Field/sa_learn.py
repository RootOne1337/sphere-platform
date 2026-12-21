"""Learn only the observation transform, with a pre-existing, frozen map."""
from Field.sa_teacher import load,TRAIN,labels
from Field.sa_adapter import simulate,features,packed
from Field import *
import psutil,torch
from torch import nn
from torch.nn import functional as fun

class Camera(nn.Module):
    def __init__(self,width=24):
        super().__init__()
        self.layers=nn.ModuleList([nn.Conv2d(14,width,3),nn.Conv2d(width,width,3),
                                  nn.Conv2d(width,width,3),nn.Conv2d(width,3,1)])
    def forward(self,x):
        for layer in self.layers[:-1]:
            x=fun.pad(x,(0,0,1,1),'replicate')
            x=torch.cat([x[:,:,:,-1:],x,x[:,:,:,:1]],3)
            x=fun.leaky_relu(layer(x),.10)
        return self.layers[-1](x)
    def export(self):
        return {k+str(i):p.detach().cpu().numpy().copy()for i,l in enumerate(self.layers)
                for k,p in (('w',l.weight),('b',l.bias))}

def loss(y,target):
    scores=[]
    for i,t in enumerate(target):
        z=y[:,i,:t.shape[-2]]
        z=z-z.mean(2,keepdim=True)
        a=(z[:,:,::2]+z[:,:,1::2])*.5
        b=(z[:,:,1::2]+torch.roll(z[:,:,::2],-1,2))*.5
        m=torch.stack([a,b],1)
        res=fun.cosine_similarity(m.flatten(2),t.flatten(2),dim=2)
        scores.append(res.mean())
    return torch.stack(scores)

def fit(x,y,train,hold,steps,seed=3703,width=24):
    torch.manual_seed(seed)
    net=Camera(width)
    opt=torch.optim.AdamW(net.parameters(),lr=.0024,weight_decay=.001)
    t0=time.perf_counter()
    history=[]
    best=-np.inf;epoch=0
    for i in range(steps):
        if i==round(.76*steps):
            for g in opt.param_groups:g['lr']=.0006
        batches=train[torch.randperm(len(train))].split(12)
        avg=[]
        for ids in batches:
            opt.zero_grad(set_to_none=True)
            out=net(x[ids])
            parts=loss(out,[u[ids]for u in y])
            total=1.-parts.mean()
            total.backward()
            opt.step()
            avg.append(parts.detach().numpy())
        with torch.no_grad():
            sc=loss(net(x[hold]),[u[hold]for u in y]).numpy()
            rec=dict(epoch=i+1,train=np.mean(avg,0).round(5).tolist(),check=sc.round(5).tolist())
            history.append(rec)
            if np.mean(sc)>best:
                epoch=i+1;best=np.mean(sc);state=net.export()
            if i%5==0 or i==steps-1:
                print(i+1,scale(time.perf_counter()-t0),np.round(rec['train'],3),np.round(sc,3),epoch,flush=True)
    return state,epoch,history

def main(tag,steps=42):
    path=CACHE/f'adapter-{tag}.npz'
    if path.exists():raise FileExistsError(path)
    rgb,codes=load()
    with np.load(TRAIN,allow_pickle=False)as data:
        keys=data['keys'].tolist();skipped=data['skipped'].tolist()
    # The validation set has no repeated views of a training location.
    dev=torch.tensor([i for i,k in enumerate(keys)if not k.startswith('hold-')])
    test=torch.tensor([i for i,k in enumerate(keys)if k.startswith('hold-')])
    x=torch.from_numpy(features(rgb))
    y=[torch.from_numpy(a.reshape(len(rgb),2,*a.shape[1:])).float()for a in labels(codes.reshape(-1,codes.shape[-1]))]
    print('training',len(dev),len(test),[tuple(w.shape)for w in y],flush=True)
    state,epoch,history=fit(x,y,dev,test,steps)
    check=Camera()
    check.load_state_dict({f'layers.{i}.{n}':torch.from_numpy(state[k+str(i)])for i in range(4)for k,n in [('w','weight'),('b','bias')]})
    with torch.no_grad():truth=check(x[:4]).numpy()
    actual=simulate(x[:4].numpy(),state)
    err=float(np.abs(truth-actual).max())
    if not np.allclose(truth,actual,atol=.00008,rtol=.0001):raise ValueError(('Inference discrepancy',err))
    np.savez(path,**state)
    save('sa-adapter-'+tag,dict(train=[keys[i]for i in dev],validation=[keys[i]for i in test],excluded=skipped,
        data=digest(TRAIN),sha256=digest(path),bytes=path.stat().st_size,inferenceMaxError=err,
        history=history,best=epoch,modes=['contrast','relief','skyline'],
        scope='Angular feature agreement at known calibration poses. Excludes later trials and all Android recordings.'))
    print('saved',path,epoch,path.stat().st_size,err,flush=True)

if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    torch.set_num_threads(3)
    main(sys.argv[1],int(sys.argv[2])if len(sys.argv)>2 else 42)
