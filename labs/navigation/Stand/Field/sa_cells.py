"""Evaluate short-list retrieval from the panoramic rays actually exposed by the wide lens."""
from Field.sa_places import *
from Field.sa_wide import raw_sweep

WIDTH=512
EL=np.linspace(.25,-.945,64).astype('f')
def sample_bank(points):
    ray=directions(np.arange(WIDTH)*math.tau/WIDTH,EL).reshape(-1,3)
    steps=np.arange(-2,3,dtype='f')*.7
    delta=np.array([[x,y,1.56]for x in steps for y in steps],dtype='f')
    jobs=[]
    for group,i in enumerate(points):
        scene=partial_scene(i)
        eyes=i[None,:]+delta
        for e in eyes:
            pix,depth=scene.sample(np.broadcast_to(e,ray.shape),ray)
            jobs.append((group,e,pix.reshape(len(EL),WIDTH,3).astype('u1'),depth.reshape(len(EL),WIDTH).astype('f2')))
        del scene
        print('Cell',group,len(jobs),flush=True)
    return tuple(map(np.stack,zip(*jobs)))

def rays_at(sw):
    im,h=sw.original
    return polar(im,h,sw.pitch,WIDTH,EL,sw.focal640)

def cache_bank(points):
    key=hashlib.sha256(points.tobytes()+REV.encode()+EL.tobytes()+b'cell1').hexdigest()[:20]
    path=CACHE/f'sites-{key}.npz'
    if not path.exists():
        a,b,c,d=sample_bank(points)
        with path.with_suffix('.partial').open('xb')as f:np.savez(f,group=a,eyes=b,pixels=c,depth=d,points=points)
        path.with_suffix('.partial').replace(path)
    return path

def samples(points=None):
    points=fixtures()if points is None else np.asarray(points,dtype=np.float32)
    if points.ndim!=2 or points.shape[1]!=3 or not 1<=len(points)<=256 or not np.isfinite(points).all():
        raise ValueError("A catalogue requires 1 to 256 finite XYZ points")
    bank=cache_bank(points)
    with np.load(bank,allow_pickle=False)as data:
        if not np.array_equal(data['points'],points):raise ValueError('Different area')
        return tuple(data[k]for k in ('group','eyes','pixels','depth'))

def descriptors_for(p):
    # A sign-invariant horizontal/vertical edge contrast survives a day/night reversal.
    from scipy.ndimage import gaussian_filter
    x=p.astype('f')
    lum=gaussian_filter(x@np.array([.299,.59,.111],'f'),.78,mode=('nearest','wrap'))
    dx=np.roll(lum,-1,1)-np.roll(lum,1,1)
    dy=np.gradient(lum,axis=0)*1.5
    direction=(dx*dx-dy*dy)/(dx*dx+dy*dy+1.)
    z=highpass(x)*np.linspace(1.5,.15,len(lum),dtype='f')[:,None]
    raw=np.stack([z,direction])
    return fft.rfft(raw/(np.linalg.norm(raw,axis=(1,2),keepdims=True)+1.e-6),axis=2)

class Cells:
    def __init__(self,points=None):
        started=time.perf_counter()
        group,eye,pix,dd=samples(points)
        self.group=group;self.eyes=eye;self.places=int(group.max()+1)
        self.bank=np.stack([descriptors_for(a)for a in pix])
        self.size=self.bank.nbytes
        self.init=scale(time.perf_counter()-started)
    def proposals(self,sw):
        px,m=rays_at(sw)
        if m.mean()<.985:return []
        ref=descriptors_for(px).conj()
        val=fft.irfft(np.einsum('ncpw,cpw->cnw',self.bank,ref),axis=2)
        out=[]
        for values in val:
            idx=values.argmax(1);score=values[np.arange(len(values)),idx]
            out.append([Hit(int(i),self.eyes[i].tolist(),angle(idx[i]*math.tau/WIDTH),scale(score[i]))for i in np.argsort(-score)])
        return out
    def shortlist(self,sw):
        peaks=self.proposals(sw)
        if not peaks:return []
        out=[]
        for pair in zip(*peaks):
            for hit in pair:
                if hit.score<.059:continue
                if any(xy(hit.eye,p.eye)<.39 and abs(angle(hit.heading-p.heading))<.035 for p in out):continue
                out.append(hit)
            if len(out)>=7:break
        return out[:7]

if __name__=='__main__':print(cache_bank(fixtures()))
