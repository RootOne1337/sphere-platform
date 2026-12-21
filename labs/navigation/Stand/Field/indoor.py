"""Directional correlation experiments on positions with little visible sky.
Read the same packed atlas, never the pose of a query at retrieval time.
"""
from Field.wide_pool import *
from Field.survey_grid import PACK,GRID
from scipy.fft import rfft,irfft
from scipy.ndimage import gaussian_filter1d

class Niche:
    def __init__(self):
        data=np.memmap(PACK,mode='r',dtype='u1').reshape(-1,192,8)
        keep=np.concatenate([np.mean((data[i:i+4096,:,0]&15)==15,axis=1)<.05 for i in range(0,len(data),4096)])
        self.raw=data[keep]
        self.ids=np.flatnonzero(keep)
        self.eyes=np.load(GRID)['eyes'][keep]
        print('roofed',len(self.eyes),flush=True)

    def decode(self,block):
        bits=self.raw[block]
        raw=np.stack((bits&15,bits>>4),3).reshape(-1,192,16)
        return raw.transpose(0,2,1).astype('f')*14,raw.transpose(0,2,1)!=15

def spherical(im,ok,small=False):
    weight=ok.astype('f')
    def avg(v):return (v*weight).sum(2,keepdims=True)/(weight.sum(2,keepdims=True)+.01)
    def norm(arr):
        a=(arr-avg(arr))*weight
        return np.clip(a/np.sqrt(avg(a*a)+32.),-2.6,2.6)
    y=norm(im)
    if not small:
        yield 'ring',y
        yield 'top',y[:,:8]
        yield 'near',y[:,9:]
        yield 'differential',norm(im-gaussian_filter1d(im,3.,axis=2,mode='wrap'))
    yield 'facade',norm(im-gaussian_filter1d(im,15.,axis=2,mode='wrap'))
    yield 'structure',norm(im-gaussian_filter1d(im,1.8,axis=1,mode='nearest'))
    yield 'contrast',norm(np.abs(im-gaussian_filter1d(im,2.,axis=2,mode='wrap')))
    yield 'outline',norm(gaussian_filter1d(im,2.,axis=2,mode='wrap'))

def ranks(q):
    h=rfft(q,axis=2)
    return h/np.sqrt((q*q).sum((1,2),keepdims=True)+80.)

def trial(tag='unseen'):
    n=Niche();all_frames=[]
    want={r['id'] for r in read(RUNS/f'g5-{tag}.json')if not r['record']['accepted']}
    keys=[]
    for name,batch in data(tag):
        if name not in want:continue
        try:sweep=calibrate(batch,tag)
        except ValueError:continue
        frames=[cv2.GaussianBlur(im,(0,0),2.65)for im in sweep.images]
        rgb,visible=polar(frames,sweep.angles,sweep.pitch,192,BANDS)
        y=rgb@np.array([.30,.55,.15],dtype='f')
        all_frames.append((y,visible));keys.append(name)
    pix,ok=map(np.stack,zip(*all_frames))
    descriptors={k:ranks(v).conj()for k,v in spherical(pix,ok)}
    keep={k:[] for k in descriptors}
    for a in range(0,len(n.ids),640):
        sl=slice(a,a+640)
        for k,r in spherical(*n.decode(sl)):
            ft=ranks(r)
            dots=np.einsum('ntk,mtk->nmk',ft,descriptors[k])
            sim=irfft(dots,n=192,axis=2)
            keep[k].append(np.stack([sim.max(2),sim.argmax(2)],2).astype('f'))
    stored={k:np.concatenate(v)for k,v in keep.items()}
    for j,key in enumerate(keys):
        out={}
        for chan,scores in stored.items():
            idx=np.argsort(-scores[:,j,0])[:1200]
            out[chan]=np.c_[n.eyes[idx],scores[idx,j,1]*math.tau/192,scores[idx,j,0],n.ids[idx]].astype('f')
        np.savez_compressed(CACHE/f'closed-{tag}-{key}.npz',**out)
    evaluate(tag,keys)
def evaluate(tag,keys):
    truth=labels(tag)
    for k in keys:
        d=truth[k];c=[]
        for chan,v in np.load(CACHE/f'closed-{tag}-{k}.npz').items():
            f=np.flatnonzero((np.linalg.norm(v[:,:3]-d['pos'],axis=1)<6)&(abs((v[:,3]-d['yaw']+math.pi)%math.tau-math.pi)<.13))
            c.append(str(f[0]+1)if len(f)else '-')
        if any(s!='-' for s in c):print(k,' '.join(c),flush=True)
if __name__=='__main__':trial(*sys.argv[1:])
