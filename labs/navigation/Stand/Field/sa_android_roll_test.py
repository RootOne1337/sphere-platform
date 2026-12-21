from Field.sa_android_roll import Roll,orientation
import math
import unittest
import numpy as np


def relative(yaw=0.,pitch=.19,tilt=0.,begin=0.,votes=55):
    return orientation(0.,pitch,math.radians(begin)).T@orientation(yaw,pitch,math.radians(tilt)),votes


class Guard(unittest.TestCase):
    def test_pure_yaw_while_looking_up(self):
        r=Roll()
        for a in range(50):
            self.assertFalse(r.update(.19,relative(yaw=.5)))
        self.assertAlmostEqual(r.angle,0.,delta=1.e-6)

    def test_stop_and_recover(self):
        r=Roll()
        self.assertTrue(r.update(.19,relative(yaw=-.14,tilt=-13.)))
        self.assertRaises(ValueError,r.confirmed)
        for _ in range(7):
            self.assertTrue(r.update(.19,(np.eye(3),50)))
        self.assertTrue(r.update(.19,relative(begin=-13.)))
        self.assertTrue(r.update(.19,relative()))
        self.assertFalse(r.update(.19,relative()))
        r.confirmed()

    def test_missing_rotation_requires_reacquisition(self):
        r=Roll()
        self.assertTrue(r.update(.19,relative(tilt=13.)))
        self.assertTrue(r.update(.19,None))
        self.assertTrue(r.update(.19,relative(begin=13.)))
        for _ in range(7):self.assertTrue(r.update(.19,relative()))

    def test_inadequate_votes_do_not_trip(self):
        r=Roll()
        self.assertFalse(r.update(.19,relative(tilt=15.,votes=8)))


if __name__=='__main__':unittest.main()
