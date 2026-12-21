import math,unittest
from Field.sa_walk_command import WalkFeedback

class Pedestrian(unittest.TestCase):
    def test_incoming_edge(self):
        for d in (.27,.32,.38,.42):
            before=math.degrees(math.atan2(d,2.90))
            after=math.degrees(math.atan2(d,WalkFeedback.lookahead(2.90,d)))
            self.assertLess(before,9.7)
            self.assertGreater(after,9.7)
            self.assertLess(after,24.)
    def test_centre_and_corner(self):
        for d in (0.,.05,.10,.12):
            self.assertEqual(WalkFeedback.lookahead(2.9,d),2.9)
            self.assertEqual(WalkFeedback.lookahead(1.42,d),1.42)
        for aim in (2.9,2.4,1.42):
            values=[WalkFeedback.lookahead(aim,d/100.)for d in range(90)]
            self.assertEqual(values,sorted(values,reverse=True))
            self.assertGreater(min(values),1.35)
            self.assertLessEqual(max(values),aim)

if __name__=='__main__':unittest.main()
