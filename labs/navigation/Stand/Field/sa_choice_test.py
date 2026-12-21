import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from Field.sa_choice import choose

class Planner(unittest.TestCase):
    def setUp(self):
        self.walk=Mock(return_value=(SimpleNamespace(total=11.),[0.,11.],{}))
        self.ride=Mock(return_value=({},SimpleNamespace(total=125.),dict(approach=11.,departure=8.)))
    def plan(self,metres,stock=True):
        return choose([0.,0.,0.],[[metres,0.,0.]],[[11.,0.,0.]]if stock else [],self.walk,self.ride)
    def test_short(self):
        (path,_,meta),proof=self.plan(11.)
        self.assertEqual(proof['chosen'],'walk')
        self.assertEqual(path['marks'],[0.,11.])
        self.ride.assert_not_called()
    def test_long(self):
        _,proof=self.plan(130.)
        self.assertEqual(proof['chosen'],'scooter')
        self.walk.assert_not_called()
    def test_detour_matters(self):
        self.ride.return_value[1].total=722.
        self.walk.return_value[0].total=148.
        _,proof=self.plan(130.)
        self.assertEqual(proof['chosen'],'walk')
        self.assertIn('estimated',proof['alternatives']['scooter'])
    def test_blocked(self):
        self.ride.side_effect=ValueError('No safe turn')
        self.walk.return_value[0].total=188.
        _,proof=self.plan(130.)
        self.assertEqual(proof['chosen'],'walk')
        self.assertEqual(proof['alternatives']['scooter']['unavailable'],'No safe turn')
        self.walk.side_effect=ValueError('No crossing')
        with self.assertRaisesRegex(ValueError,'No verified route'):self.plan(130.)
    def test_no_inventory(self):
        _,proof=self.plan(11.,False)
        self.assertEqual(proof['chosen'],'walk')
        self.ride.assert_not_called()
    def test_unexpected_error_is_visible(self):
        self.walk.side_effect=RuntimeError('Corrupt map')
        with self.assertRaises(RuntimeError):self.plan(11.)

if __name__=='__main__':unittest.main()
