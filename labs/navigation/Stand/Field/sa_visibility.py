"""Second-generation illumination signatures over the unchanged resident map."""
from Field import *
from Field.sa_adapter import packed,simulate,features
from Field.sa_normal_search import Extra,search
from Field.sa_adaptive import observation,pool,selected
from Field.sa_compact import warm,INFO
from contextlib import closing

MODELS={'expanded':'42f25cb45bb39486c5fd84ba826b597e53d9d3c205d735f5519497908b4c65e5',
        'angular':'14b244b0f193142200a2b64c6976ce89248f4043e848abc29bc3b4f7e569f68e'}

def weights(name):
    if name not in MODELS:raise ValueError(name)
    p=SOURCE/f'camera-{name}-v1.npz'
    if digest(p)!=MODELS[name]:raise ValueError('Different visibility transform')
    with np.load(p,allow_pickle=False)as f:state=dict(f)
    if len(state)!=8 or any(q.dtype!=np.float32 or not np.isfinite(q).all() for q in state.values()):
        raise ValueError('Invalid network')
    return state

def fraction(image):
    # The choice depends on pixels only. Low brightness and a compressed
    # dynamic range increase the contribution from relit training examples.
    lum=image@np.array([.30,.55,.15],'f')
    a,m,b=np.percentile(lum,[10,50,90])
    x=np.clip((54.-m)/21.,0.,1.)
    z=np.clip((52.-(b-a))/27.,0.,1.)
    return float(.72*x*z)

def blend(v,u,p):
    x=v*(1.-p)+u*p
    norm=np.linalg.norm(x,axis=(1,2),keepdims=True)
    return x/np.maximum(norm,1.e-5)

class Visibility(Extra):
    def __init__(self):
        self.appearance=weights('expanded')
        self.lowlight=weights('angular')
        super().__init__()

    def calibrated(self,sw,stop):
        tic=time.perf_counter()
        rgb,y=observation(sw,self.appearance)
        if stop.is_set():return
        vectors=packed(y)
        w=fraction(rgb)
        if w>.02:
            other=packed(simulate(features(rgb),self.lowlight))
            vectors=[blend(a,b,w)for a,b in zip(vectors,other)]
        c,r,sky=vectors
        inf=scale(time.perf_counter()-tic)
        scores=[];heads=[]
        for mode,vector in (('sky',sky),('contrast',c),('relief',r)):
            if stop.is_set():return
            if mode=='sky':a,b=self.metre.sky.evaluate(vector[0])
            else:a,b=self.metre.correlate(np.ascontiguousarray(vector[0].T,'f2'),mode)
            scores.append(a);heads.append(b)
        if stop.is_set():return
        votes,head=pool(scores,heads)
        groups=[selected(self.metre.eyes,x,z,520)for x,z in [(votes,head),*zip(scores,heads)]]
        for x in groups:
            if not np.isfinite(x).all():raise ValueError('Non-finite proposal')
        return groups,dict(seconds=scale(time.perf_counter()-tic),inference=inf,relit=scale(w),peaks=[scale(x[0,4])for x in groups])

def grade(group,tag,kind='visibility'):
    from Field.sa_frontier import source,BATCHES
    from Field.sa_paired import evaluate
    from Field.sa_compact import WEIGHTS
    mode={'visibility':Visibility,'normal':Extra}[kind]
    config=lambda b:source(group,b)
    if not (RESULTS/f'summary-sa-paired-single-{group}-a.json').is_file():
        raise ValueError('First cohort has not been graded')
    lights=BATCHES[group][2]
    return evaluate(tag,method=search,bank_class=mode,warm=warm,config=config,prefix=group,hours=lights,
        external=dict(overlay=digest(INFO),calibration=MODELS if mode is Visibility else WEIGHTS,
                      lights=[list(x)for x in lights],purpose='replay on the same captured sweeps'))

def probe(tag,keys):
    from Field.sa_campaign import decide_case
    from Field.sa_benchmark import summarize
    with closing(Visibility())as b:
        warm(b)
        for key in keys:decide_case(b,key,tag,search)
    return summarize(tag,keys)

if __name__=='__main__':
    if sys.argv[1]=='probe':probe(sys.argv[2],sys.argv[3:])
    else:grade(*sys.argv[1:])
