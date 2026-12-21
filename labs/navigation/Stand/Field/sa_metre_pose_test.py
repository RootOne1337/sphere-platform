"""Exercise the combined lookup without an atlas, labelled examples, or a compute device."""
from Field.sa_metre_pose import prepare,channels
from Field.sa_wide import LiveSweep,OPTICS
import math
import numpy as np

class TestFold:
    def __init__(self):
        self.eyes=np.arange(1024*3,dtype='f').reshape(-1,3)
        self.calls=[]
    def evaluate(self,vector,mode,region):
        assert vector.shape==(16,192) and np.isfinite(vector).all()
        self.calls.append(mode+str(region))
        return np.linspace(-1,1,1024,dtype='f'),(np.arange(1024)%192).astype('u1')

def smoke():
    rng=np.random.default_rng(998532)
    az=-np.arange(16)*math.tau/16
    field,pitch=OPTICS[1]
    bank=type('Lookup',(),{})()
    for lo,hi,expected in [(78,94,['contrast2','contrast0']),(5,47,['relief0','contrast1']),(8,231,['contrast0','relief0'])]:
        frames=[rng.integers(lo,hi,(360,640,3),dtype='u1')for _ in az]
        sw=LiveSweep(frames[::2],az[::2]);sw.pitch=pitch;sw.original=frames,az
        sw.focal640=320./math.tan(math.radians(.5*field))
        bank.metre=TestFold()
        groups,meta=prepare(bank,sw)
        assert bank.metre.calls==list(groups)==expected,(meta,groups.keys())
        for positions in groups.values():
            assert positions.shape==(600,6)
            assert positions[0,5]==1023 and np.isclose(positions[0,3],math.tau*(1023%192)/192)
    print('PASS: 3 exposures, 6 lookups, 600 ranked angular proposals each')

if __name__=='__main__':smoke()
