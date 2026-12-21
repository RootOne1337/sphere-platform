import unittest
import numpy as np
from Field.arc import Arc
from Field.sa_waypoints import visits,fit


class OrderedStops(unittest.TestCase):
    def test_return_cannot_steal(self):
        road=Arc([[0,0,0],[20,0,0],[20,1,0],[0,1,0]])
        self.assertEqual(fit(road,[[5,.9,0],[17,0,0],[5,.9,0]]),[5.,17.,36.])

    def test_shortest_error_when_no_conflict(self):
        road=Arc([[0,0,0],[20,0,0],[20,1,0],[0,1,0]])
        self.assertEqual(fit(road,[[5,.9,0]]),[36.])

    def test_no_double_count(self):
        road=Arc([[0,0,0],[20,0,0]])
        self.assertIsNone(fit(road,[[5,0,0],[5,0,0]]))

    def test_floor(self):
        road=Arc([[0,0,0],[20,0,0],[30,6,6],[20,0,6],[0,0,6]])
        station=fit(road,[[5,.1,6]])[0]
        self.assertAlmostEqual(road.at(station)[2],6.)
        self.assertIsNone(fit(road,[[5,.1,3]]))

    def test_wrong_order_and_right_limit(self):
        road=Arc([[0,0,0],[20,0,0]])
        self.assertIsNone(fit(road,[[14,.2,0],[8,0,0]]))
        self.assertIsNone(fit(road,[[14,0,0]],end=12.))

    def test_seated_ride(self):
        trace=np.array([[i,0,i,0,1.1]for i in range(20)]+[[20+i,0,20-i,1,1.1]for i in range(21)])
        data=visits(trace,[[4,.9,0],[14.,0,0],[4,.9,0]])
        self.assertEqual([x['second']for x in data],[4.,14.,36.])
        self.assertEqual(visits(trace,[[8.,0.,6.]]),[])
        self.assertEqual(len(visits(trace[:18],[[6.,0.,0.],[6.,0.,0.]])),1)


if __name__=='__main__':unittest.main()
