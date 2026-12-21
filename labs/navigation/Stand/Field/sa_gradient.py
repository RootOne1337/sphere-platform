"""A GPU index of normalized vertical change on 16 nonuniform latitudes.
Derived on-device from the original 4-bit map. No extra panorama cache on disk.
"""
from Field.horizon import *
from scipy.ndimage import gaussian_filter1d
from Field.sa_wide import raw_sweep,packet,NATIVE

def constants():
    mat=.063*np.gradient(np.eye(16),BANDS.astype('d'),axis=0)
    weights=gaussian_filter1d(np.eye(7)[3],.85,mode='constant',truncate=3.5)
    prefix='#define SPHERE_VERTICAL 1\n'
    for name,row in [('WG',weights),('G0',np.r_[0,np.diag(mat,-1)]),('G1',np.diag(mat)),('G2',np.r_[np.diag(mat,1),0])]:
        prefix+='__constant double '+name+'['+str(len(row))+']={'+','.join(f'{v:.15f}'for v in row)+'};\n'
    return prefix

def derivative(y):
    g=gaussian_filter1d(y,.85,axis=-1,mode='wrap',truncate=3.5)
    dx=np.roll(g,1,axis=-1)-np.roll(g,-1,axis=-1)
    dy=np.gradient(g,BANDS,axis=-2)*.063
    return dy/np.sqrt(dx**2+dy**2+8.)

def standard(x,mask):
    n=mask.sum(-1,keepdims=True).clip(1)
    d=(x-(x*mask).sum(-1,keepdims=True)/n)*mask
    s=np.sqrt((d*d).sum(-1,keepdims=True)/n)
    return d/(s+.33*np.mean(s,axis=-2,keepdims=True)+.001)

WEIGHTS=np.array([0.,0.,.45,.65,.82,1.,1.,1.,1.,1.,1.,1.,1.,.94,.76,.55],'f')
def panorama(sw):
    im,h=sw.original
    return polar([cv2.GaussianBlur(x,(0,0),3.7)for x in im],h,sw.pitch,LOBES,BANDS,sw.focal640)

def data(y,visible,weights=WEIGHTS):
    v=standard(derivative(y),visible)
    return np.ascontiguousarray((v.T*weights)/(LOBES*50.*weights.sum()),dtype='f')

class Vertical(Horizon):
    def __init__(self,limit=None,sky=218):
        super().__init__(limit,sky,prefix=constants())
    def search(self,sw,n=200,weights=WEIGHTS):
        px,ok=panorama(sw)
        raw=self.evaluate(data(px@np.array([.30,.55,.15],'f'),ok,weights)).copy()
        return raw,self.heading.copy()

def verify():
    bank=Vertical(4096)
    count=min(25,bank.count)
    pixels=np.fromfile(PACK,'u1',count*STRIDE).reshape(count,LOBES,8)
    q=np.stack((pixels&15,pixels>>4),axis=-1).reshape(count,LOBES,16).transpose(0,2,1).astype('d')
    raw=np.where(q==15,bank.sky,q*14.)
    expected=np.rint(np.clip(standard(derivative(raw),np.ones_like(raw)),-2.5,2.5)*50).astype('i1')
    actual=np.empty((count,192,16),dtype='i1')
    cl.enqueue_copy(bank.queue,actual,bank.atlas)
    error=np.abs(actual.transpose(0,2,1).astype(int)-expected)
    print('encoding',int(error.max()),int(np.count_nonzero(error)),flush=True)
    if error.max()>1:raise ValueError('Different CPU and GPU gradients')
    for test in (3,7,12):
        query=data(np.roll(raw[test],-19,axis=1),np.ones((16,192)))
        scores=bank.evaluate(query)
        exact=np.array([(np.roll(actual[test],-j,axis=0)*query).sum()for j in range(192)])
        if abs(scores[test]-exact.max())>.00004 or bank.heading[test]!=exact.argmax():raise ValueError('Wrong rotation')
    print('score and rotation verified',flush=True)

def diagnostic(bank):
    for k in range(14):
        name=f'offset-{k:02d}'
        sw,_=raw_sweep(*packet(name),1)
        tic=time.perf_counter()
        score,heading=bank.search(sw)
        q=next(s for s in read(NATIVE/f'{name}-truth.json')['skeleton']if s[0]>=0)
        error=np.abs((heading.astype('f')*math.tau/192-q[9]+math.pi)%math.tau-math.pi)
        pos=np.linalg.norm(bank.eyes-q[13:16],axis=1)
        near=(error<.13)&(pos<8.)
        print(name,scale(time.perf_counter()-tic),int(near.sum()),
          [int((v>v[near].max()).sum())if near.any()else None for v in (score,score*bank.factor)],
          scale(pos[score.argmax()]),flush=True)
if __name__=='__main__':
    verify()
    if '--full'in sys.argv:diagnostic(Vertical())
