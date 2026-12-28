import math
import unittest
from dataclasses import replace

from scripts.pilot.black_russia_scooter_physics import DEFAULT, State, grade_at, seed, step


class Dynamics(unittest.TestCase):
    def test_idle_steer_and_brake_never_start(self):
        for power in (0, -1):
            s = State(0.0, 2.0, 89.0, 0.0)
            for _ in range(8):
                s = step(s, power, 55, 0.16, grade=-0.1)
            self.assertEqual((s.x, s.y, s.heading, s.speed), (0.0, 2.0, 89.0, 0.0))

    def test_axis_and_lag(self):
        s = step(State(0, 0, 0, 0), 1, -30, 0.14)
        self.assertEqual(s.speed, 0)
        s = step(s, 1, -30, 0.16)
        self.assertGreater(s.speed, 4)
        self.assertGreater(s.x, 0)
        self.assertAlmostEqual(s.heading, 0)
        s = step(s, 1, -30, 0.1)
        self.assertGreater(s.heading, 0)
        s = step(State(0, 0, 90, 12), 0, 0, 0.2)
        self.assertGreater(s.y, 0)
        self.assertLess(abs(s.x), 0.04)

    def test_release_is_not_instant(self):
        a = seed(0, 0, 0, 15, [(1, 0, 0.23)])
        self.assertGreater(step(a, 0, 0, 0.1).speed, 15)
        self.assertLess(step(a, 0, 0, 0.65).speed, 15)
        b = seed(0, 0, 0, 15, [(0, 0, 0.23)])
        self.assertLess(step(b, 0, 0, 0.1).speed, 15)
        self.assertEqual(a.speed, 15)
        self.assertEqual(a.x, 0)

    def test_seed_matches_replay(self):
        s = State(0.0, 0.0, 0.0, 4.0)
        hist = [(1, -26, 0.138), (1, -25, 0.127), (0, 14, 0.137), (0, -18, 0.13)]
        for p, w, d in hist:
            s = step(s, p, w, d)
        t = seed(s.x, s.y, s.heading, s.speed, hist)
        self.assertEqual(t, s)
        self.assertEqual(step(s, 1, 7, 0.21), step(t, 1, 7, 0.21))

    def test_grade(self):
        sample = [(0, 1.3, 1.0, 0.0), (1, 1.3, 1.1, 1.0), (4, 1.3, 1.4, 4.0)]
        for station in (0.0, 0.9, 2.0, 4.0):
            self.assertAlmostEqual(grade_at(sample, station), 0.1)
        with self.assertRaises(ValueError):
            grade_at(sample, -0.1)
        s = State(0, 0, 0, 20)
        self.assertAlmostEqual(step(s, 0, 0, 0.25, grade=0.1).speed, 20 - 0.25 * (10.6 + 6.5))
        self.assertGreater(step(s, 0, 0, 0.25, grade=-0.1).speed, step(s, 0, 0, 0.25).speed)

    def test_brake_floor(self):
        s = step(State(1, 2, -179, 11), -1, 0, 0.6)
        self.assertEqual(s.speed, 0.0)
        self.assertEqual(step(s, -1, -50, 1.0).x, s.x)
        self.assertTrue(s.in_speed_range)
        self.assertFalse(replace(s, speed=33.0).in_speed_range)

    def test_symmetry(self):
        p = replace(DEFAULT, course_bias=0)
        left = step(State(0, 0, 0, 16), 0, -40, 0.5, p)
        right = step(State(0, 0, 0, 16), 0, 40, 0.5, p)
        self.assertAlmostEqual(left.x, right.x)
        self.assertAlmostEqual(left.y, -right.y)
        self.assertAlmostEqual(left.heading, -right.heading)
        self.assertGreater(left.heading, 0)

    def test_invalid_inputs(self):
        for state, p, w, d in [
            (State(0, 0, 0, -1), 0, 0, 0.12),
            (State(0, 0, math.nan, 0), 0, 0, 0.12),
            (State(0, 0, 0, 0), 2, 0, 0.12),
            (State(0, 0, 0, 0), 0, 101, 0.12),
            (State(0, 0, 0, 0), 0, 0, 0.0),
        ]:
            with self.assertRaises(ValueError):
                step(state, p, w, d)


if __name__ == "__main__":
    unittest.main()
