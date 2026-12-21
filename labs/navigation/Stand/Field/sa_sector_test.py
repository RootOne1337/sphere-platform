import math,unittest
from Field.sa_sector import independent

def view(i,h,p=0.,held=False):
    return dict(frame=i,az=math.radians(h),eye=[2.,0.,p],stable=True,usable=True,heldout=held,initial=not held)

class Independent(unittest.TestCase):
    def setUp(self):
        self.group=[view(1,174.),view(2,-169.,.01,True),view(3,-153.,.04)]
    def test_wrap(self):
        result=independent(self.group)
        self.assertEqual(result['span'],33.)
        self.assertEqual(result['diameter'],.04)
    def test_same_camera_frame_is_not_verification(self):
        self.assertIsNone(independent([self.group[0]]*8))
        self.assertIsNone(independent([self.group[0],view(2,-169.),self.group[2]]))
    def test_shifted_or_unstable(self):
        for x in (dict(usable=False),dict(stable=False),dict(eye=[2.,0.,.08]),dict(az=math.radians(-156.))):
            self.assertIsNone(independent([self.group[0],dict(self.group[1],**x),self.group[2]]))

if __name__=='__main__':unittest.main()
