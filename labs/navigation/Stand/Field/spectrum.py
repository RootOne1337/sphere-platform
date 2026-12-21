"""Evaluate alternate lighting observations and profile normalization on a fixed candidate map."""
from Field.campaign import *

norm_kernel=r"""
__kernel void lengths(__global const char8* atlas,__global float* denom,int offset){
   int i=get_global_id(0)+offset;
   float8 sum=(float8)0.f;
   for(int j=0;j<72;j++){
     float8 x=convert_float8(atlas[i*72+j]);
     sum+=x*x;
   }
   denom[i]=rsqrt(.105f+(dot(sum.lo,(float4)(.8f,1.f,1.3f,1.6f))+
                       dot(sum.hi,(float4)(1.3f,1.f,.75f,.65f)))/(2500.f*72.f*8.4f));
}
"""
class Spectrum(Packed):
    def __init__(self):
        super().__init__()
        start=time.perf_counter()
        norm=cl.Program(self.ctx,norm_kernel).build(cache_dir=str(CACHE)).lengths
        d=cl.Buffer(self.ctx,cl.mem_flags.WRITE_ONLY,self.count*4)
        for j in range(0,self.count,524288):
            norm(self.queue,(min(524288,self.count-j),),None,self.gpu,d,np.int32(j))
        self.factor=np.empty(self.count,'f')
        cl.enqueue_copy(self.queue,self.factor,d)
        if not np.isfinite(self.factor).all():raise ValueError('Corrupt lengths')
        self.init+=time.perf_counter()-start
        self.partial=self.factor**.55

def profile(y,mask,importance):
    def mean(a):return (mask*a).sum(1,keepdims=True)/mask.sum(1,keepdims=True).clip(1)
    y=(y-mean(y))*mask
    scale_y=np.maximum(5,np.std(y)*.44)
    norm=np.clip(y/np.sqrt(mean(y*y)+scale_y**2),-2.5,2.5)
    q=norm.T*np.array(importance)
    shifted=np.stack([q[::2],np.roll(q[1::2],1,axis=0)])
    return np.ascontiguousarray(shifted/28800,dtype='f').reshape(144,8)

def variants(sweep):
    coarse=[cv2.GaussianBlur(im,(0,0),4.0)for im in sweep.images]
    pixel,ok=polar(coarse,sweep.angles,sweep.pitch)
    mask=ok.copy()
    rgb=pixel.astype(float)
    y=rgb@[.30,.55,.15]
    default=[.8,1,1.3,1.6,1.3,1.,.75,.65]
    yield 'lum',profile(y,mask,default)
    # Sky changes brightness polarity at dusk. Estimate its colour from upper, flat rays.
    h,z=polar(coarse,sweep.angles,sweep.pitch,360,np.linspace(.47,.025,15))
    samples=h[z & (np.indices(z.shape)[0]<6)]
    if not len(samples):return
    keys,counts=np.unique(np.rint(samples/8).astype(int),return_counts=True,axis=0)
    sky=keys[counts.argmax()]*8
    diff=np.linalg.norm(rgb-sky,axis=2)
    confidence=np.exp(-.5*(diff/12)**2)
    confidence[4:]=0
    corrected=y+.77*(np.maximum(122.,np.percentile(y,98)*1.6)-y)*confidence
    yield 'sky',profile(corrected,mask,default)
    sign=y.copy();sign[:4]*=-1
    yield 'invert',profile(sign,mask,[1.,1.,1.4,1.1,1.1,.85,.67,.67])
    # Ground receives no sky lighting estimate. Preserve its distinctive curb and paving structure.
    yield 'low',profile(y,mask,[.04,.10,.22,.52,1.85,1.82,1.51,1.31])

def test(bank,sweep,k=100):
    outcome={}
    for name,q in variants(sweep):
        raw=bank.evaluate(q)
        for tag,w in (('',raw),('N',raw*bank.factor)):
            hits=bank.select(w,k,4.)
            outcome[name+tag]=[asdict(h)for h in hits]
    return outcome

def evaluate(work,bank,known):
    scores={}
    for key,sweep in work:
        result=test(bank,sweep)
        write(CACHE/('variants-'+key+'.json'),result)
        if key in known:
            truth=known[key];scores[key]={}
            for channel,hits in result.items():
                ranks=[j+1 for j,h in enumerate(hits)if math.dist(truth['pos'],h['eye'])<5
                           and abs(angle(truth['yaw']-h['heading']))<math.radians(12)]
                scores[key][channel]=min(ranks,default=0)
            print(key,*scores[key].values(),flush=True)
        else:
            print(key,[(c,np.round(h[0]['eye'],1).tolist())for c,h in result.items()],flush=True)
    return scores

def fixture_inputs(ids):
    for name,imgs,_ in retained():
        if not ids or name in ids:yield name,observe(imgs)
    for r in read(CAPTURE/'inputs.json'):
        name=r['id']
        if name not in ids:continue
        views=get_images(name)
        try:sweep=observe(views)
        except ValueError:
            try:frames,az,pitch=canonical(views,*adjust(views,np.arange(8)*-math.pi/4)[:3])
            except ValueError:continue
            sweep=observe(frames,calibrated=(az,pitch))
        yield name,sweep
def trial():
    from Field.context import archived_sweep
    bank=Spectrum()
    for tag in ('02-10','03-10'):
        r=read(RUNS/f'bundle-{tag}.json')
        evaluate([(tag,archived_sweep(r))],bank,{})
    truth={q['id']:q for q in read(RESULTS/'summary-evidence.json')['captures']+read(CAPTURE/'truth.json')}
    names=[q for q in truth if q.startswith('S')and int(q[1:])%12 in (1,2,3,4)]
    scores=evaluate(fixture_inputs(set(names)|{q.name for q in (HOME/'temp/matrix').iterdir()}),bank,truth)
    write(RUNS/'variants.json',scores)
if __name__=='__main__':trial()
