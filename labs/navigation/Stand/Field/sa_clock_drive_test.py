import unittest
from Field.sa_clock_drive import integrate,segments


class SensorClock(unittest.TestCase):
    def test_press_at_end(self):
        v,s=integrate(5.5084,.1519,{'s'},0.,[(13.42097,'w',0),(13.51831,'s',1)],13.5189)
        self.assertGreater(v,5.6)
        self.assertGreater(s,.8)
        self.assertLess(s,.95)

    def test_output_after_camera(self):
        v,s=integrate(6.,.12,{'s'},0.,[(1.05,'s',1)],1.)
        self.assertEqual((v,s),integrate(6.,.12,set(),0.,[],1.))

    def test_brake_and_release(self):
        events=[(.82,'w',1),(.89,'a',1),(.92,'w',0),(.93,'s',1),(.97,'s',0)]
        p=list(segments(events,1.,.1,{'a'}))
        self.assertEqual([sorted(keys-{'a'})for _,keys in p],[['w'],[],['s'],[]])
        self.assertAlmostEqual(sum(t for t,_ in p),.1)
        self.assertAlmostEqual(p[2][0],.04)

    def test_zero_time_and_no_change(self):
        self.assertEqual(integrate(5.,0.,{'w'},0.,[],2.),(5.,0.))
        v,s=integrate(5.,.08,{'s'},0.,[],2.)
        self.assertAlmostEqual(v,5.-28.*.08)
        self.assertAlmostEqual(s,.04*(v+5.))


if __name__=='__main__':unittest.main()
