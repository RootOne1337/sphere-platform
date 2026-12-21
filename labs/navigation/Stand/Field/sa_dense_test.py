"""Check OpenCL against independent host filters, angles and scores before any registered trial."""
from Field.sa_dense import *

def ref_features(y):
    log=np.repeat(np.repeat(y,2,axis=1),2,axis=2)
    image=np.exp(log)-12.
    return {k:v for k,v in signals(image,np.ones_like(image),192,16)if k in MODES}
def compare(bank,mode,ref):
    n=len(ref)
    bank.decode_tile(0,n,MODES.index(mode))
    tile=np.empty((n,WIDTH,HEIGHT),'i1')
    cl.enqueue_copy(bank.queue,tile,bank.ref)
    a=ref-ref.mean(2,keepdims=True)
    s=np.sqrt((a*a).mean(2,keepdims=True))
    z=np.rint(np.clip(a/(s+.4*s.mean(1,keepdims=True)+.0001),-2.5,2.5)*50.)
    err=abs(z-tile.transpose(0,2,1))
    print(mode,scale(err.mean()),int(err.max()),int((err>0).sum()),flush=True)
    if err.mean()>.012 or err.max()>2:raise ValueError('Feature drift')
    for test,roll in ((5,8),(21,94),(41,176)):
        obs=np.roll(ref[test],-roll,axis=1)
        raw,d=bank.evaluate(obs,mode,1)
        query=template(obs,REGIONS[1]).astype('f')
        other=tile[test].astype('f')*.02
        cross=np.array([(np.roll(other,-j,axis=0)*query).sum()for j in range(192)])/np.sqrt(np.sum(other*other)+100.)
        if abs(raw[test]-cross.max())>.0015 or (d[test]!=cross.argmax()and cross[d[test]]<cross.max()-.0002):
            raise ValueError((mode,test,roll,d[test],raw[test],cross.max(),cross.argmax()))
def validate():
    bank=Metre(128)
    raw=np.fromfile(STORE,'u1',128*STEP).reshape(-1,STEP)
    features=ref_features(decode(raw))
    for mode in MODES:compare(bank,mode,features[mode])
    print('passed',flush=True)
if __name__=='__main__':validate()
