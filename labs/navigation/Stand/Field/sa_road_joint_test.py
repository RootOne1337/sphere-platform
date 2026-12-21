import unittest
from Field.sa_road_joint import choose


class Competition(unittest.TestCase):
    def row(self,high=.6,low=.55,shift=0.,forward=2.,angle=.025):
        return dict(high=high,low=low,total=high+low,coast=abs(forward),forward=forward,
                    angle=angle,shift=shift)

    def test_incomplete(self):
        self.assertEqual(choose([]),(None,'insufficient'))
        for low,high in ((.63,.02),(.11,.87)):
            self.assertEqual(choose([self.row(high,low)]),(None,'weak'))

    def test_road_and_scenery_need_to_agree(self):
        original=self.row(.46,.57)
        other=self.row(.75,.65,4.63,6.24)
        self.assertEqual(choose([original,other]),(1,'corrected'))
        self.assertEqual(choose([other,original]),(0,'corrected'))
        self.assertEqual(choose([original,self.row(.74,.50)]),(None,'conflict'))
        self.assertEqual(choose([original,self.row(.465,.58)]),(None,'ambiguous'))

    def test_veto_large_displacements(self):
        self.assertEqual(choose([self.row()]),(0,'anchored'))
        for step in (8.5,-.51):
            self.assertEqual(choose([self.row(.66,.62,4.6,step)]),(None,'outside'))
        self.assertEqual(choose([self.row(.7,.74,4.6,5.8,.51)]),(None,'outside'))


if __name__=='__main__':unittest.main()
