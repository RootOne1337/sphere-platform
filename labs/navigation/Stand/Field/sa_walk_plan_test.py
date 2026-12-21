import unittest
from Field.sa_walk_plan import visits,complete,regions,np
from Field.sa_series import checked

class Walking(unittest.TestCase):
    def trace(self):
        samples=np.zeros((8,13))
        samples[:,0]=np.arange(8)*.25
        samples[:,2]=[0.,3.,5.,8.,12.,8.,5.,2.]
        samples[:,4]=.91
        samples[:,12]=1.
        return samples
    def test_return(self):
        goals=[[5.,0.,0.],[12.,0.,0.],[5.,0.,0.],[2.,0.,0.]]
        s=self.trace()
        hits=visits(s,goals)
        self.assertEqual([q['seconds']for q in hits],[.5,1.,1.5,1.75])
        self.assertTrue(complete(s,goals,hits))
        s[2,4]+=5
        self.assertFalse(complete(s,goals,visits(s,goals)))
    def test_distinct_visits(self):
        s=self.trace()
        self.assertEqual(len(visits(s,[[5.,0.,0.]]*3)),2)
        self.assertFalse(complete(s,[[12.,0.,0.]],visits(s,[[12.,0.,0.]])))
        s[3,11]=1
        self.assertFalse(complete(s,[[2.,0.,0.]],visits(s,[[2.,0.,0.]])))
        s[:,12]=0
        self.assertEqual(visits(s,[[2.,0.,0.]]),[])
    def test_fixture(self):
        q=dict(name='walk-experiment',mode='walk',spawn=[23.,14.,2.,-90.],go=[[15.,20.,2.],[17.,45.,1.]])
        job=checked(q)
        self.assertNotIn('zone',job)
        self.assertEqual(job['spawn'],q['spawn'])
        for delta in [dict(name='delivery-example'),dict(site=1),dict(registered=True),
            dict(spawn=[0,0,1]),dict(spawn=[0,1,1,371]),dict(spawn=[False,1,1,1]),dict(mode='other'),
            dict(go=[[14.,3.,np.nan]]),dict(spawn=[0,1,0,np.inf])]:
            self.assertRaises(ValueError,checked,dict(q,**delta))
    def test_elevation(self):
        self.assertRaises(ValueError,regions,[[1.,0.,0.],[32.,12.,50.]])
        self.assertRaises(ValueError,regions,[[np.nan,0.,0.],[1.,2.,3.]])
        for v in regions([[0.,0.,0.],[36.,28.,4.]]):
            self.assertLessEqual(abs(v[2]-4.),7.4)

if __name__=='__main__':unittest.main()
