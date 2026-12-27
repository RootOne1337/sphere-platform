"""Synthetic local textures and counterexamples. No game images are stored."""

from __future__ import annotations

import math
import unittest
from types import SimpleNamespace

import cv2
import numpy as np

from scripts.pilot.black_russia_field import offset
from scripts.pilot.black_russia_localizer import ORIGIN, PXM
from scripts.pilot.black_russia_radar import CLEAN, Uncertain, wrap
from scripts.pilot.black_russia_snow_fit import (
    _directions,
    _patch,
    _region,
    _seed,
    _signals,
    snow_fit,
)

XY = (82.75, -137.4)
YAW = 91.4


def synthetic(kind="town", xy=XY, yaw=YAW, bg=(92, 76, 88), arrow=True):
    raster = np.full((int(2 * ORIGIN), int(2 * ORIGIN)), 29, np.uint8)
    dx, dy = offset(yaw)
    cx = ORIGIN + (xy[0] - dx) * PXM
    cy = ORIGIN - (xy[1] - dy) * PXM
    patch = raster[int(cy) - 96 : int(cy) + 96, int(cx) - 96 : int(cx) + 96]
    if kind == "town":
        random = np.random.default_rng(1160)
        for _ in range(120):
            x, y = random.integers(10, 180, 2)
            w, h = random.integers(4, 16, 2)
            cv2.rectangle(
                patch,
                (int(x), int(y)),
                (int(x + w), int(y + h)),
                int(random.choice([55, 82, 111, 135])),
                -1,
            )
        cv2.line(patch, (12, 82), (174, 104), 82, 4)
        cv2.line(patch, (84, 166), (120, 16), 63, 3)
    elif kind in ("sparse", "faint"):
        for x, y in [(65, 78), (125, 112), (120, 72), (68, 119), (74, 104), (113, 85)]:
            cv2.rectangle(patch, (x, y), (x + 8, y + 8), 82 if kind == "sparse" else 60, -1)
    elif kind == "repeat":
        y, x = np.indices(patch.shape)
        patch[((x % 8) < 4) & ((y % 8) < 4)] = 95
    elif kind == "stripe":
        patch[:, ::8] = 112
        patch[:, 1::8] = 112
    # Render the synthetic camera directly, independently of the estimator.
    matrix = cv2.getRotationMatrix2D((cx, cy), 90 - yaw, 2.0)
    matrix[:, 2] += [116 - cx, 116 - cy]
    atlas = cv2.warpAffine(raster, matrix, (234, 234)).astype(np.float32)
    d = atlas - 29
    roi = (
        np.stack((bg[0] + 0.82 * d, bg[1] + 0.70 * d, bg[2] + 0.72 * d), axis=-1)
        .round()
        .astype(np.uint8)
    )
    if arrow:
        shape = np.int32([[116, 103], [118, 104], [127, 127], [116, 122], [105, 127], [114, 104]])
        cv2.fillPoly(roi, [shape], (15, 199, 244))
    return raster, roi


class TintTests(unittest.TestCase):
    def assert_pose(self, p, xy=XY, yaw=YAW):
        self.assertLess(math.dist(xy, p.xy), 0.04)
        self.assertLess(abs(wrap(p.yaw - yaw)), 0.08)
        self.assertGreater(p.detail, 0.97)
        self.assertGreater(p.luma, 0.97)
        self.assertFalse(p.broad)

    def test_varied_backgrounds(self):
        for bg in [(92, 76, 88), (31, 24, 43), (105, 89, 80)]:
            m, h = synthetic(bg=bg)
            self.assert_pose(snow_fit(h, m, [82.55, -137.6], 91.0))

    def test_varied_locations_and_yaws(self):
        for xy, yaw in [
            ((968.0, -564), -48.5),
            ((-1480, 1207), 164),
            ((0.0, 0.0), 0.0),
            ((2200, -1199), -103),
        ]:
            m, h = synthetic(xy=xy, yaw=yaw)
            self.assert_pose(snow_fit(h, m, xy, yaw), xy, yaw)

    def test_saturated_specks_and_icons(self):
        m, h = synthetic()
        rng = np.random.default_rng(42)
        for point in rng.integers(30, 205, (45, 2)):
            cv2.circle(h, tuple(point), 2, (189, 189, 193), -1)
        for p in [(91, 153), (141, 89), (65, 80)]:
            cv2.rectangle(h, p, (p[0] + 15, p[1] + 13), (170, 170, 170), -1)
        original = h.copy()
        self.assert_pose(snow_fit(h, m, XY, YAW))
        np.testing.assert_array_equal(original, h)

    def test_source_geometry_and_invalid_seeds(self):
        m, h = synthetic()
        for args in [
            (h[:, 1:], m, XY, YAW),
            (h.astype(float), m, XY, YAW),
            (h, m[:20], XY, YAW),
            (h, m, (False, 0), YAW),
            (h, m, XY, float("nan")),
            (h, m, (1, float("inf")), YAW),
            (h, m, XY, 200),
            (h, m, (4000, 0), YAW),
            (h, m, np.zeros((2, 2)), YAW),
        ]:
            with self.assertRaises(Uncertain):
                snow_fit(*args)

    def test_bad_prior_and_wrong_orientation(self):
        m, h = synthetic()
        for xy, yaw in [((84.6, -135.2), 93.1), ((79.1, -137), YAW), (XY, 97), (XY, -88)]:
            with self.assertRaises(Uncertain):
                snow_fit(h, m, xy, yaw)

    def test_single_axis_and_periodic_patterns_fail(self):
        for kind in ("stripe", "repeat", "flat"):
            m, h = synthetic(kind=kind)
            with self.assertRaises(Uncertain):
                snow_fit(h, m, XY, YAW)

    def test_mixed_halves_fail(self):
        m, h = synthetic()
        selected = CLEAN & (np.arange(234) < 116)
        h[selected] = np.roll(h, 5, axis=0)[selected]
        with self.assertRaises(Uncertain):
            snow_fit(h, m, XY, YAW)

    def test_sparse_distributed_edges_still_constrain_position(self):
        m, h = synthetic("sparse")
        (a, mask), _, _, _ = _signals(h)
        self.assertLess(float(np.sqrt((a * a).sum() / mask.sum())), 10)
        self.assert_pose(snow_fit(h, m, [82.55, -137.6], 91.0))
        with self.assertRaisesRegex(Uncertain, "snow_sparse_pose"):
            snow_fit(h, m, XY, 92.1)
        with self.assertRaisesRegex(Uncertain, "snow_quality"):
            snow_fit(h, m, (82.45, -137.70), YAW)
        m, h = synthetic("faint")
        with self.assertRaisesRegex(Uncertain, "snow_energy"):
            snow_fit(h, m, XY, YAW)

    def test_flat_derivatives_fail_without_numeric_warning(self):
        m, h = synthetic()
        patch = _patch(m, SimpleNamespace(xy=XY, yaw=YAW))
        with np.errstate(all="raise"), self.assertRaisesRegex(Uncertain, "snow_direction"):
            _directions(np.zeros_like(patch), patch, CLEAN)

    def test_half_pixel_seed_cannot_resolve_one_pixel_shift(self):
        m, h = synthetic()
        shifted = h.copy()
        shifted[CLEAN] = np.roll(h, 1, 1)[CLEAN]
        for image in (h, shifted):
            with self.assertRaises(Uncertain):
                snow_fit(image, m, (XY[0] - 0.49, XY[1]), YAW)

    def test_half_fit_cannot_cancel_out_a_large_correction(self):
        m, h = synthetic()
        pose = snow_fit(h, m, XY, YAW)
        _, raw, light, tint = _signals(h)
        patch = _patch(m, pose)
        keep = raw & (np.arange(234) < 116)
        _region(h, m, _seed(np.array(XY), YAW), pose, light, tint, patch, keep, False)
        seed = _seed(np.array(XY) + np.r_[0.8, 0], YAW)
        with self.assertRaisesRegex(Uncertain, "snow_region_disagreement"):
            _region(h, m, seed, pose, light, tint, patch, keep, False)

    def test_missing_side_or_arrow_fail(self):
        m, h = synthetic()
        h[CLEAN & (np.arange(234) > 116)] = [177, 177, 177]
        with self.assertRaises(Uncertain):
            snow_fit(h, m, XY, YAW)
        m, h = synthetic(arrow=False)
        with self.assertRaisesRegex(Uncertain, "arrow"):
            snow_fit(h, m, XY, YAW)

    def test_colour_evidence_required_even_with_matching_brightness(self):
        m, h = synthetic()
        h[CLEAN, 0] = h[CLEAN, 1] + 16
        h[CLEAN, 2] = h[CLEAN, 1] + 12
        with self.assertRaisesRegex(Uncertain, "region_signal"):
            snow_fit(h, m, XY, YAW)
        m, h = synthetic(bg=(72, 72, 72))
        with self.assertRaisesRegex(Uncertain, "tint"):
            snow_fit(h, m, XY, YAW)

    def test_map_only_translation_is_not_a_valid_small_correction(self):
        m, h = synthetic()
        for axis in (0, 1):
            for d in (-1, 1, -2, 2, 7):
                shifted = h.copy()
                shifted[CLEAN] = np.roll(h, d, axis=axis)[CLEAN]
                with self.assertRaises(Uncertain):
                    snow_fit(shifted, m, XY, YAW)

    def test_exact_replay_needs_external_freshness(self):
        m, h = synthetic()
        self.assertEqual(snow_fit(h, m, XY, YAW), snow_fit(h.copy(), m, XY, YAW))
