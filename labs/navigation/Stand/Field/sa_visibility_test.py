import unittest
from Field.sa_visibility import fraction,weights,blend,np,simulate,features,packed

class Visibility(unittest.TestCase):
    def test_domain(self):
        image=np.zeros((1,32,384,3),'f')+24
        self.assertAlmostEqual(fraction(image),.72)
        self.assertEqual(fraction(image+93),0)
        image[:,:,::4]=180
        self.assertEqual(fraction(image),0)
    def test_norm(self):
        rgb=np.random.default_rng(42).integers(4,110,(1,32,384,3),dtype='u1')
        features0=features(rgb)
        a,b=[packed(simulate(features0,weights(name))) for name in ('expanded','angular')]
        for v,u in zip(a,b,strict=True):
            c=blend(v,u,.45)
            self.assertEqual(c.dtype,np.float32)
            self.assertTrue(np.isfinite(c).all())
            self.assertAlmostEqual(np.linalg.norm(c),1.,places=5)
            self.assertTrue(np.allclose(blend(v,u,0),v,atol=.000001))
        self.assertRaises(ValueError,weights,'missing')
    def test_circular(self):
        rgb=np.random.default_rng(811).integers(0,224,(1,32,384,3),dtype='u1')
        for mode in ('angular','expanded'):
            state=weights(mode)
            before=simulate(features(rgb),state)
            after=simulate(features(np.roll(rgb,72,axis=2)),state)
            self.assertTrue(np.allclose(np.roll(before,36,axis=-1),after,atol=2.e-5))

if __name__=='__main__':unittest.main()
