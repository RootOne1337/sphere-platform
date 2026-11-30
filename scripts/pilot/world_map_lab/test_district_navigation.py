import math
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from scripts.pilot.world_map_lab import check_journey_rgb, district_pavement, scooter_turn


def open_step(nav, start, xy, mode):
    return {"moved": True, "position": [*xy, start[2]]}


class DistrictNavigationTest(unittest.TestCase):
    def test_detail_image_recovers_pure_turn_without_translation(self):
        w, h, focal = 640, 360, 201.0
        source = cv2.GaussianBlur(
            np.random.default_rng(719).integers(0, 255, (h, w), dtype=np.uint8), (5, 5), 0
        )
        depth = np.full((h, w), 20 * 128, dtype=np.uint16)
        k = np.array([[focal, 0, (w - 1) / 2], [0, focal, (h - 1) / 2], [0, 0, 1]])
        start = np.zeros(5)
        end = start.copy()
        end[3] = 0.045
        c, s = math.cos(end[3]), math.sin(end[3])
        rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
        current = cv2.warpPerspective(source, k @ rotation @ np.linalg.inv(k), (w, h))
        fit = check_journey_rgb.correct(start, [source, depth, current], focal, sparse_scene=True)
        self.assertIsNotNone(fit)
        self.assertGreater(fit[2], 50)
        self.assertLess(np.linalg.norm(fit[0]), 0.06)
        self.assertAlmostEqual(fit[1], end[3], delta=0.003)

    def test_turn_leaves_recovery_facing_route(self):
        with patch.object(scooter_turn, "movement_step", open_step):
            p, h = [0.0, 0.0, 0.0], math.pi
            moves = scooter_turn.turn_sequence(None, p, h, [6.0, 0.0], 0.0, 4.8)
            self.assertTrue(moves)
            self.assertLessEqual(sum(gear < 0 for gear, _ in moves) * scooter_turn.LENGTH, 4.81)
            for gear, steer in moves:
                p, h = scooter_turn.advance_arc(None, p, h, gear, steer)
            self.assertLess(abs(h), 0.67)
            self.assertLess(abs(math.remainder(math.atan2(-p[1], 6 - p[0]) - h, math.tau)), 0.86)

    def test_no_mesh_exit_yields_no_turn(self):
        with patch.object(
            scooter_turn, "movement_step", return_value={"moved": False, "position": [0, 0, 0]}
        ):
            self.assertFalse(
                scooter_turn.turn_sequence(None, [0.0, 0.0, 0.0], math.pi, [6, 0], 0.0, 8.0)
            )

    def test_paint_does_not_bridge_blocked_body(self):
        path = [[0.0, 0.0, 0.0], [3.0, 0.0, 0.0]]
        with patch.object(
            district_pavement, "movement_step", return_value={"moved": False, "position": path[0]}
        ):
            self.assertEqual(district_pavement.blocked_segment(None, path), 0)

    def test_native_movement_requires_supported_surface(self):
        with patch.object(district_pavement, "movement_step", open_step):
            surface = SimpleNamespace(crossings_on=lambda path: None)
            self.assertIsNone(
                district_pavement.executable_route(surface, None, [[0, 0, 0], [3, 0, 0]])
            )


if __name__ == "__main__":
    unittest.main()
