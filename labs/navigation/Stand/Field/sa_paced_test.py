import math
import unittest
from Field.sa_paced import Paced,delay


class Controller(unittest.TestCase):
    def test_limit_straight_repetition(self):
        def simulate(peak=.01,lateral=.12,course=.069,need=.065,active=1):
            return delay(1.,1,active,.93,6.4,.15,course,.01,.03,lateral,need,dict(peak=peak))
        self.assertEqual(simulate(),'single')
        self.assertEqual(simulate(active=0),'settle')
        self.assertIsNone(simulate(peak=.12))
        self.assertIsNone(simulate(need=.15))
        self.assertIsNone(simulate(lateral=.6))

    def test_clean_release_and_resumption(self):
        damper=Paced()
        damper.predict=lambda *args:(0.,.042)
        def trial(t):
            row=dict(peak=.001)
            k=damper.steer(t,.06,7.,.1,.067,.002,.001,.20,[],row)
            self.assertEqual(row['decided'],k)
            return k
        self.assertEqual([trial(t)for t in (0.,.075,.152)],[1,0,1])
        damper.flush()
        self.assertEqual(damper.impulse,-math.inf)
        self.assertEqual(trial(.225),1)


if __name__=='__main__':unittest.main()
