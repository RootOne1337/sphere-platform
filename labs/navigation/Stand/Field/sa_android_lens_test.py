"""Independent focal-recovery checks with explicit pinhole rays."""
import unittest
import numpy as np
from Field.refine import rays_from_matches
from Field.sa_android_lens import camera_system,candidate


def pinhole(first,second=None):
    rng=np.random.default_rng(2160)
    pixel=rng.uniform([10,10],[469,259],(550,2))
    empty=np.zeros((len(pixel),3))
    def take(f):
        return rays_from_matches(empty,pixel,.87,-.123,480,270,f*.75,0)[1]
    truth=take(first)
    if second is not None:truth[::2]=take(second)[::2]
    world=truth*rng.uniform(3.,56.,(len(pixel),1))
    noisy=pixel+rng.normal(0,.14,pixel.shape)
    inputs=rays_from_matches(world,noisy,.87,-.123,480,270,204*.75,0)
    return camera_system(inputs,.87,-.123)


class Lens(unittest.TestCase):
    def test_increase_or_decrease(self):
        for f in (201.9,205.6):
            found,_=candidate(pinhole(f),204.)
            self.assertAlmostEqual(found,f,delta=.1)

    def test_keep_good_anchor(self):
        self.assertIsNone(candidate(pinhole(204.),204.))

    def test_refuse_split(self):
        self.assertIsNone(candidate(pinhole(202.,206.),204.))

    def test_refuse_large_change(self):
        self.assertIsNone(candidate(pinhole(214.),204.))

    def test_no_measurements(self):
        self.assertIsNone(candidate(None,204.))


if __name__=='__main__':unittest.main()
