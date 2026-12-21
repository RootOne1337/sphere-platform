"""Rotation and shape contracts of the query-only calibration code."""
from Field.sa_adaptive import *
from Field.sa_campaign import packet
from Field.sa_wide import raw_sweep

def test():
    weights=get_weights()
    rng=np.random.default_rng(8156946)
    x=rng.uniform(0.,245.,(3,32,384,3)).astype('f')
    base=packed(simulate(features(x),weights))
    assert [a.shape for a in base]==[(3,16,96),(3,16,96),(3,8,96)]
    for shift in (-41,-9,1,18,47,63):
        rolled=packed(simulate(features(np.roll(x,shift*4,2)),weights))
        for a,b in zip(base,rolled):
            np.testing.assert_allclose(np.roll(a,shift,2),b,atol=.00002,rtol=.00004)
    try:features(x[:,:,:-1])
    except ValueError:pass
    else:raise AssertionError('Accepted malformed camera lattice')
    a=np.full(139,.15,'f');a[0]=.56;a[1]=.55
    b=np.zeros(139,'B');c=b.copy();c[1]=190;c[0]=100
    scores,head=pool([a,a,a],[c,b,b])
    assert scores.argmax()==1 and int(head[1])==0
    for level in (0.,70.,248.):
        q=packed(simulate(features(np.full((1,32,384,3),level,'f')),weights))
        if not all(np.isfinite(v).all()for v in q):raise AssertionError('Unstable response')
    sw,_=raw_sweep(*packet('district-01'),1)
    raw,y=observation(sw,weights)
    assert raw.shape==(1,32,384,3)and y.shape==(1,3,16,192)
    print('Calibration identity, six circular shifts, wrap-around vote, flat images, and camera shapes verified')

if __name__=='__main__':test()
