import math
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from Field import sa_road_witness as objects,sa_road_flow as motion,sa_recover


class ObjectCheck(unittest.TestCase):
    def test_missing_and_flat_peaks(self):
        self.assertEqual(objects.verdict(None),'insufficient')
        group=dict(quality=.61,centre=.60,gap=.062,shift=0.)
        self.assertEqual(objects.verdict(group),'anchored')
        for change,state in [({'gap':.003},'ambiguous'),({'shift':4.8},'displaced'),
                             ({'centre':.31},'ambiguous'),({'quality':float('nan')},'insufficient')]:
            self.assertEqual(objects.verdict({**group,**change}),state)

    def test_no_unbounded_correction(self):
        eye=np.zeros(3)
        for offset,gap in [(4.8,.038),(-3.2,.09),(9.6,.24)]:
            study=dict(quality=.73,centre=.41,gap=gap,shift=offset,dz=0.,offset=[0.]*4)
            with patch.object(objects,'compare',return_value=study),patch.object(objects,'alignment') as align:
                result,info=objects.confirm(None,(None,102.),eye,0.,eye,0.)
                self.assertIsNone(result)
                align.assert_not_called()
                self.assertEqual(info['state'],'displaced')

    def test_visual_loss_brakes_before_rechecking(self):
        line=SimpleNamespace(at=lambda s:np.zeros(3))
        v=SimpleNamespace(fail=4,strips=motion,slope=0.)
        self.assertTrue(sa_recover.needs_brake(v,line,4.))
        v.strips=None
        self.assertFalse(sa_recover.needs_brake(v,line,4.))

    def test_bad_motion_not_a_pose_seed(self):
        im=np.ones((54,96,3),'uint8')
        with patch.object(motion,'match')as match:
            for prev,field,expected,dt in [(None,102.,.3,.09),(im,102.,.1,.3),(im,102.,-.3,.1),
                                            (im,102.,math.nan,.1),(im,0.,.2,.1)]:
                self.assertIsNone(motion.advance(prev,im,field,0.,0.,expected,dt)[1])
            match.assert_not_called()
            for hit in [(1.6,.01,[.93,.7]),(.5,0.,[.90,.04]),(.5,.04,[.73,.4]),
                        (.45,0.,[math.nan,.3]),(math.inf,0.,[.8,.3])]:
                match.return_value=hit
                self.assertIsNone(motion.advance(im,im,102.,0.,0.,.5,.1)[1])
            match.return_value=(.45,.002,[.82,.33])
            self.assertEqual(motion.advance(im,im,102.,0.,0.,.5,.1)[1]['metres'],.45)


if __name__=='__main__':unittest.main()
