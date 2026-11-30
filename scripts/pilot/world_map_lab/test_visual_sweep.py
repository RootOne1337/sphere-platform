"""Check sweep measurements from images including a repeated camera frame."""

import math
import unittest

import cv2
import numpy as np

from scripts.pilot.world_map_lab.visual_sweep import canonicalize, observed_views


class VisualSweepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(9056)
        texture = rng.integers(0, 256, (480, 1440, 3), dtype=np.uint8)
        cls.texture = cv2.GaussianBlur(texture, (0, 0), 0.9)

    def view(self, yaw, pitch=-0.13):
        y, x = np.indices((360, 640), dtype=np.float32)
        u, v = (x - 320) / 201, (y - 180) / 201
        forward = math.cos(pitch) + v * math.sin(pitch)
        altitude = math.sin(pitch) - v * math.cos(pitch)
        heading = yaw - np.arctan2(u, forward)
        angle = np.arctan2(altitude, np.hypot(forward, u))
        sx = (heading % math.tau) * (1440 / math.tau)
        sy = (math.pi / 2 - angle) * (480 / math.pi)
        return cv2.remap(self.texture, sx, sy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)

    def test_unmeasured_irregular_turns(self):
        degrees = [0, 33, 58, 94, 128, 158, 191, 219, 255, 291, 322, 356]
        frames = [self.view(math.radians(d)) for d in degrees]
        output, measure = canonicalize(frames)
        self.assertEqual(len(output), 4)
        self.assertLess(measure["closureErrorDeg"], 1)
        self.assertAlmostEqual(measure["lastHeading"], math.radians(-4), delta=0.015)
        self.assertAlmostEqual(measure["pitch"], -0.13, delta=0.025)
        for i, img in enumerate(output):
            ground = self.view(i * math.pi / 2)[65:-65, 110:-110].mean(2)
            result = img[65:-65, 110:-110].mean(2)
            self.assertGreater(np.corrcoef(ground.ravel(), result.ravel())[0, 1], 0.82)

    def test_identical_frames_do_not_count_as_turns(self):
        frame = self.view(0.4)
        with self.assertRaisesRegex(ValueError, "stationary_camera"):
            canonicalize([frame] * 5)

    def test_low_contrast_sweep_keeps_original_rgb_levels(self):
        frames = [
            cv2.convertScaleAbs(self.view(math.radians(d)), alpha=0.16, beta=55)
            for d in range(0, 361, 30)
        ]
        result, geometry = canonicalize(frames)
        self.assertTrue(geometry["localContrastPairs"])
        self.assertLess(geometry["closureErrorDeg"], 1)
        self.assertAlmostEqual(geometry["pitch"], -0.13, delta=0.025)
        lo = min(frame.min() for frame in frames)
        hi = max(frame.max() for frame in frames)
        for target in result:
            visible = target[65:-65,110:-110]
            self.assertGreaterEqual(visible.min(), lo)
            self.assertLessEqual(visible.max(), hi)

    def test_panning_with_variable_pitch(self):
        yaw = np.radians([0, 31, 59, 94, 121, 155, 187, 217, 245, 275, 307, 338, 365])
        frames = [self.view(float(a), -0.13 + 0.027 * math.sin(a)) for a in yaw]
        output, measure = canonicalize(frames)
        self.assertAlmostEqual(measure["pitch"], -0.13, delta=0.006)
        for i, img in enumerate(output):
            ground = self.view(i * math.pi / 2)[65:-65, 110:-110].mean(2)
            result = img[65:-65, 110:-110].mean(2)
            self.assertGreater(np.corrcoef(ground.ravel(), result.ravel())[0, 1], 0.82)

    def test_partial_sweep_has_no_global_scan(self):
        with self.assertRaisesRegex(ValueError, "angular_coverage_incomplete"):
            canonicalize([self.view(math.radians(a)) for a in (0, 24, 49, 73, 101)])

    def test_partial_search_excludes_unobserved_directions(self):
        frames = [self.view(math.radians(a)) for a in (0, 24, 49, 73, 101)]
        images, measure, masks = observed_views(frames)
        self.assertGreater(measure["maxGapDeg"], 250)
        self.assertTrue(masks[0][180, 320])
        self.assertTrue(masks[1][180, 320])
        self.assertFalse(masks[2][180, 320])
        for image, mask in zip(images, masks, strict=True):
            self.assertFalse(np.any(image[~mask]))

    def test_short_sweep_cannot_establish_partial_pose(self):
        frames = [self.view(math.radians(a)) for a in (0, 8, 16, 24)]
        with self.assertRaisesRegex(ValueError, "insufficient_observed_rotation"):
            observed_views(frames)

    def test_untextured_frames_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "insufficient_rotation_matches"):
            canonicalize([np.zeros((360, 640, 3), np.uint8)] * 5)

    def test_returning_to_a_known_view_bridges_a_lost_intermediate_frame(self):
        angles = [0, 40, 80, 120, 160, 200, 240, 280, 320]
        frames = [self.view(math.radians(a)) for a in angles]
        frames[3] = np.zeros_like(frames[3])
        _, info, _ = observed_views(frames, reconnect=True)
        self.assertNotIn(3, info["sourceIds"])
        self.assertEqual(info["sourceIds"][-1], 8)
        self.assertAlmostEqual(math.degrees(info["lastHeading"]), -40, delta=1)
        with self.assertRaisesRegex(ValueError, "insufficient_connected_views"):
            observed_views(frames[:-1] + [np.zeros_like(frames[0])], reconnect=True)


if __name__ == "__main__":
    unittest.main()
