from unittest import TestCase
from Field.sa_sensor import interval
from Field.sa_visibility_speed import Pace


class Intervals(TestCase):
    def test_video_delta_survives_queue_jitter(self):
        self.assertAlmostEqual(interval(6.10,6.,33.14,33.08,.35),.06)

    def test_bad_stream_uses_wall_time(self):
        for t in (None,2.,4.,4.22,float('nan'),float('inf')):
            self.assertAlmostEqual(interval(5.1,5.,t,4.,.35),.10)

    def test_bound_and_first(self):
        self.assertEqual(interval(3.,None,2.,1.,.35),0.)
        self.assertEqual(interval(8.,7.,35.,34.,.35),.35)
        self.assertEqual(interval(2.,3.,5.18,5.1,.35),0.)

    def test_daylight_is_unchanged(self):
        p=Pace()
        row={'t':3.,'accepted':True}
        p.observe(row,False,.13)
        self.assertEqual(p.request(row,7.2,.3,.81),7.2)

    def test_sun_and_braking(self):
        p=Pace()
        for i in range(13):
            r={'t':4.+.08*i,'accepted':i>4}
            p.observe(r,True,.085)
        self.assertLessEqual(p.request(r,7.5,.1,.4),3.55)
        self.assertEqual(p.request(r,.82,.1,.4),.82)
        for i in range(20):
            r={'t':5.2+.08*i,'accepted':True}
            p.observe(r,False,.14)
        self.assertEqual(p.request(r,7.4,.09,.38),7.4)

    def test_flash_does_not_accelerate(self):
        p=Pace()
        for i in range(13):
            r={'t':4.+.1*i,'accepted':True}
            p.observe(r,i<10,.073)
        self.assertLess(p.request(r,7.2,.0,.0),7.2)
