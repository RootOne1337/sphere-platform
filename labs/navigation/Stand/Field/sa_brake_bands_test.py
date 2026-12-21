from unittest import TestCase
from unittest.mock import patch
from Field import sa_brake_bands as b


class BrakeBounds(TestCase):
    def setUp(self):
        self.p=b.np.array([47.,-188.,16.8])
        self.full=(object(),114.61)

    def test_bad_priors_never_start(self):
        with patch.object(b,'seeds')as f:
            for yaw,hint,travel in ((0.,1.5,2.),(0.,0.,b.np.nan),(b.np.inf,0.,0.)):
                self.assertIsNone(b.estimate(None,self.full,self.p,yaw,hint,travel))
            self.assertIsNone(b.estimate(None,(None,70.),self.p,0.,0.,1.))
            f.assert_not_called()

    def test_surface_confidence_is_not_a_fix(self):
        with patch.object(b,'seeds',return_value=[(self.p,0.,.98)]),patch.object(b,'fit_pose',return_value=None):
            self.assertIsNone(b.estimate(None,self.full,self.p,0.,0.,1.))

    def test_distance_rotation_and_reverse_bounds(self):
        with patch.object(b,'seeds',return_value=[(self.p,0.,.98)]):
            for d,az in ((-.7,.0),(6.,.0),(2.,.84)):
                with patch.object(b,'fit_pose',return_value=(self.p+[d,0.,0.],az,{})):
                    self.assertIsNone(b.estimate(None,self.full,self.p,0.,0.,1.))

    def test_declines_after_timeout(self):
        with patch.object(b,'seeds')as f:
            self.assertIsNone(b.estimate(None,self.full,self.p,.1,.1,2.,budget=0.))
            f.assert_not_called()
