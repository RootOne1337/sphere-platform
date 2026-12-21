"""High points can suggest a rotation, never absolute coordinates."""
from unittest import TestCase
from Field.sa_lights import np,consensus,lights


class ObservedRotation(TestCase):
    def setUp(self):
        self.prev=np.array([[-.64,.18,63],[-.18,.12,70],[.03,.22,65],[.38,.26,58],[.72,.09,73]])

    def test_one_missing_and_two_new(self):
        next_frame=np.r_[self.prev[[0,2,3,4]]+[-.128,.01,-5],[[.14,.11,39],[.57,.31,53]]]
        result=consensus(self.prev,next_frame)
        self.assertAlmostEqual(result['radians'],-.128,places=5)
        self.assertEqual(result['count'],4)

    def test_duplicates(self):
        q=np.repeat(self.prev[0:1],4,axis=0)
        self.assertIsNone(consensus(q,q))

    def test_grid_is_ambiguous(self):
        p=np.array([[-.8,.16,65],[-.55,.29,63],[-.28,.13,66]])
        self.assertIsNone(consensus(p,np.r_[p,p+[.36,0.,0.]]))

    def test_no_features(self):
        e,v=lights(self.prev,np.zeros((504,896,3),'u1'),114.61)
        self.assertEqual(len(e),0)
        self.assertIsNone(v)

    def test_disagree(self):
        self.assertIsNone(consensus(self.prev,self.prev+[0.,.11,0.]))

    def test_insufficient_extent(self):
        q=self.prev.copy()
        q[:,1]=.19
        self.assertIsNone(consensus(q,q))
