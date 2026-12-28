"""Numerical checks of passive walking dynamics."""

import math
import unittest

from scripts.pilot.black_russia_walk_physics import (
    DIRECTION_GAIN,
    RUN_SPEED,
    State,
    reanchor,
    replay,
    step,
)


class Physics(unittest.TestCase):
    def setUp(self):
        self.home = State(0.0, 0.0, 0.0)

    def test_idle_forward_release(self):
        self.assertIsNone(self.home.bearing)
        self.assertEqual(step(self.home, None, 20).xy, (0, 0))
        motion = step(self.home, 0, 2.0)
        self.assertAlmostEqual(motion.distance, RUN_SPEED * (2.0 - 0.4705))
        self.assertAlmostEqual(motion.x, motion.distance)
        self.assertAlmostEqual(motion.y, 0.0)
        self.assertAlmostEqual(motion.v, RUN_SPEED)
        self.assertEqual(motion.bearing, 0.0)
        end = step(motion, None, 0.62)
        self.assertEqual(end.v, 0.0)
        self.assertIsNone(end.bearing)
        self.assertAlmostEqual(end.x - motion.x, 1.0965)
        self.assertEqual(step(end, None, 130).xy, end.xy)
        self.assertEqual(self.home.xy, (0, 0))
        self.assertEqual(self.home.distance, 0.0)

    def test_initial_ramp(self):
        s = self.home
        for dt, v in [(0.15, 0), (0.08, 1.72), (0.34, 1.72), (0.175, 4.3)]:
            s = step(s, 0, dt)
            self.assertAlmostEqual(s.v, v)
        self.assertAlmostEqual(step(self.home, 0, 0.23).distance, 0.0688)
        self.assertAlmostEqual(step(self.home, 0, 1.0).distance, 2.27685)

    def test_odd_symmetry_and_separate_headings(self):
        a, b = [step(self.home, c, 3.0) for c in (10, -10)]
        self.assertAlmostEqual(a.x, b.x)
        self.assertAlmostEqual(a.y, -b.y)
        self.assertAlmostEqual(a.yaw, -b.yaw)
        self.assertGreater(a.yaw, 0)
        self.assertAlmostEqual(a.bearing - a.yaw, 10 * DIRECTION_GAIN)
        self.assertAlmostEqual(a.yaw_rate, 5.8532, places=5)

    def test_axis_and_wrap(self):
        n = step(State(1, 2, 90), 0, 1)
        self.assertAlmostEqual(n.x, 1.0)
        self.assertGreater(n.y, 2)
        b = step(State(0, 0, 179.5), 12, 2.0)
        self.assertGreaterEqual(b.yaw, -180.0)
        self.assertLess(b.yaw, -150.0)

    def test_delayed_response_and_exit(self):
        a = step(self.home, 0, 1.0)
        b = step(a, 10, 0.12)
        self.assertEqual(b.yaw, 0)
        self.assertGreater(b.bearing, 1)
        c = step(b, 10, 2.0)
        d = step(c, 0, 1.0)
        self.assertAlmostEqual(d.yaw - c.yaw, 5.8532 * (0.162 + 0.122), delta=0.003)
        self.assertLess(abs(d.yaw_rate), 0.01)
        self.assertLess(abs(d.offset), 0.001)
        self.assertEqual(d.v, RUN_SPEED)

    def test_short_pulse_is_not_erased(self):
        s = step(step(self.home, 0, 2), -12, 0.05)
        self.assertEqual(s.yaw, 0.0)
        self.assertEqual(s.bearing, 0.0)
        b = step(s, 0, 0.18)
        self.assertLess(b.bearing, 0.0)
        self.assertLess(b.yaw, 0.0)

    def test_subdivision_invariance(self):
        coarse = fine = self.home
        for c, n in [
            (0, 103),
            (10, 22),
            (-13, 15),
            (-4, 73),
            (0, 11),
            (21, 552),
            (None, 26),
            (None, 56),
            (0, 105),
        ]:
            coarse = step(coarse, c, n * 0.01)
            for _ in range(n):
                fine = step(fine, c, 0.01)
            self.assertLess(math.dist(fine.xy, coarse.xy), 0.0005)
            self.assertAlmostEqual(fine.yaw, coarse.yaw, delta=0.0005)
            self.assertAlmostEqual(fine.distance, coarse.distance, places=8)
            self.assertAlmostEqual(fine.v, coarse.v)

    def test_reanchor_preserves_dynamics(self):
        a = step(self.home, 10, 2)
        b = reanchor(a, 0.0, 0.0, 0.0)
        c = step(a, 0, 0.1)
        d = step(b, 0, 0.1)
        self.assertEqual(b.xy, (0.0, 0.0))
        self.assertAlmostEqual(d.yaw, c.yaw - a.yaw)
        self.assertGreater(d.yaw, 0)
        self.assertAlmostEqual(c.v, d.v)
        self.assertAlmostEqual(c.distance, d.distance)
        self.assertAlmostEqual(c.offset, d.offset)

    def test_rejects_bad_units_and_nonfinite(self):
        for c in (2100, -21.01, True, float("nan"), float("inf"), "0"):
            with self.assertRaises(ValueError):
                step(self.home, c, 0.2)
        for dt in (-0.001, float("nan"), float("inf"), True, None):
            with self.assertRaises(ValueError):
                step(self.home, 0, dt)
        with self.assertRaises(ValueError):
            reanchor(self.home, float("nan"), 0, 90)
        with self.assertRaises(ValueError):
            State(0, 0, float("inf"))
        self.assertIs(step(self.home, 3, 0.0), self.home)

    def test_replay_commands_precede_intervals(self):
        a = dict(seq=2, ms=2300, cmd=1050)
        b = dict(seq=3, ms=2600, cmd=-450, x=2300, y=77)
        c = dict(seq=4, ms=2820)
        states = replay(self.home, [a, b, c])
        self.assertEqual(len(states), 3)
        self.assertIs(states[0], self.home)
        self.assertEqual(states[1], step(self.home, 10.5, 0.30))
        self.assertEqual(states[-1], step(states[1], -4.5, 0.22))
        self.assertGreater(states[-1].v, 0)
        self.assertEqual(states, replay(self.home, [a, b, dict(c, cmd=0)]))

    def test_replay_rejects_bad_rows(self):
        a = dict(seq=2, ms=100, cmd=0)
        b = dict(seq=3, ms=260)
        for rows in (
            [],
            [a, a],
            [a, dict(b, seq=5)],
            [a, dict(b, ms=701)],
            [dict(seq=2, ms=100), b],
            [dict(a, cmd=False), b],
            [dict(a, cmd=2101), b],
            [dict(a, cmd=0.02), b],
            [a, dict(b, ms=None)],
        ):
            with self.assertRaises(ValueError):
                replay(self.home, rows)


if __name__ == "__main__":
    unittest.main()
