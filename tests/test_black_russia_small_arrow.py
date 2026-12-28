"""Known-angle numerical probes and negative controls. No captured pixels."""

import math
import unittest

import cv2
import numpy as np

from scripts.pilot.black_russia_small_arrow import fallback


def resize(native, side):
    low = cv2.resize(native, (side, side), interpolation=cv2.INTER_AREA)
    return cv2.resize(low, (234, 234), interpolation=cv2.INTER_LINEAR)


def glyph(angle, *, shift=(0, 0), constant=False):
    """Independent 5x raster of a symmetric polygon."""
    f = np.full((234, 234, 3), (100, 87, 83), dtype=np.uint8)
    q = (np.arange(200, dtype=np.float32) + 0.5) / 5 - 20.0
    r = math.radians(angle)
    u = math.cos(r) * q[None, :] - math.sin(r) * q[:, None]
    v = -math.sin(r) * q[None, :] - math.cos(r) * q[:, None] - 0.55
    inside = (u < 11.3) & (u > -14.25) & (abs(v) < 6.60 - 0.49 * u) & (u > -8.97 - 0.50 * abs(v))
    edge = (u < 12.5) & (u > -15.75) & (abs(v) < 8.1 - 0.49 * u) & (u > -10.6 - 0.50 * abs(v))
    ink = np.full((200, 200, 3), (100, 87, 83), dtype=np.uint8)
    ink[edge] = (25, 25, 25)
    ink[inside] = (96, 220, 255)
    if not constant:
        ink[inside & (v > 0)] = (77, 176, 211)
    x, y = shift
    f[96 + y : 136 + y, 96 + x : 136 + x] = cv2.resize(ink, (40, 40), interpolation=cv2.INTER_AREA)
    return f


def error(a, b):
    return abs((a - b + 180) % 360 - 180)


def probes():
    for step in range(360):
        angle = step + 0.37
        frame = glyph(angle)
        for side in (117, 156):
            found = fallback(resize(frame, side), side=side)
            yield angle, side, found, None if found is None else error(found, angle)


def negatives(native):
    # All edits occur on the high-resolution numeric test array, before
    # either resampling pass. This tests the same pixel-grid constraints.
    for name, color in [
        ("hidden", (26, 32, 31)),
        ("bright_box", (96, 220, 255)),
        ("orange_box", (15, 160, 231)),
        ("dark_box", (77, 176, 211)),
    ]:
        f = native.copy()
        f[94:138, 94:138] = (100, 87, 83)
        f[103:130, 104:129] = color
        yield name, f
    f = native.copy()
    f[96:136, 96:136] = (100, 87, 83)
    f[104:129, 104:116] = (77, 176, 211)
    f[104:129, 116:128] = (96, 220, 255)
    yield "two_color_box", f
    for name, box, color in [
        ("centre_strip", (112, 120, 99, 133), (96, 220, 255)),
        ("cross_strip", (102, 131, 112, 120), (96, 220, 255)),
        ("hidden_centre", (112, 120, 112, 120), (25, 25, 25)),
        ("cover_top", (98, 134, 99, 111), (35, 40, 52)),
        ("cover_base", (98, 134, 122, 133), (35, 40, 52)),
    ]:
        f = native.copy()
        x1, x2, y1, y2 = box
        f[y1:y2, x1:x2] = color
        yield name, f
    for name, x, y in [("second_close", 34, 0), ("second_far", -49, -41)]:
        f = native.copy()
        f[100 + y : 132 + y, 100 + x : 132 + x] = np.rot90(native[100:132, 100:132])
        yield name, f
    f = native.copy()
    f[96:136, 96:136] = np.flip(native[96:136, 96:136], axis=1)
    yield "reversed_halves", f
    f = native.copy()
    f[96:136, 96:136] = (100, 87, 83)
    f[96:136, 102:142] = native[96:136, 96:136]
    yield "off_centre", f
    for name, a, b in [("large", 56, 56), ("small", 30, 30)]:
        f = native.copy()
        f[96:136, 96:136] = (100, 87, 83)
        f[116 - b // 2 : 116 + b // 2, 116 - a // 2 : 116 + a // 2] = cv2.resize(
            native[96:136, 96:136], (a, b)
        )
        yield name, f


class LowResolution(unittest.TestCase):
    def test_numeric_direction(self):
        for side in (117, 156):
            for angle in (20, 45, 87):
                found = fallback(resize(glyph(angle), side), side=side)
                self.assertIsNotNone(found)
                self.assertLess(error(found, angle), 1.0)

    def test_independent_sweep(self):
        estimates = list(probes())
        for s in (117, 156):
            accepted = [r[-1] for r in estimates if r[1] == s and r[-1] is not None]
            self.assertGreater(len(accepted), 195)
            self.assertLess(max(accepted), 1.0)

    def test_two_arrows_occlusions_and_boxes(self):
        for angle in (20, 45, 87, 135):
            for side in (117, 156):
                for name, frame in negatives(glyph(angle)):
                    with self.subTest(angle=angle, side=side, name=name):
                        self.assertIsNone(fallback(resize(frame, side), side=side))

    def test_one_colour(self):
        for s in (117, 156):
            self.assertIsNone(fallback(resize(glyph(87, constant=True), s), side=s))

    def test_rejects_bad_resolution_grid_units(self):
        face = glyph(87)
        self.assertIsNone(fallback(face))
        self.assertIsNone(fallback(resize(face, 156)))
        self.assertIsNone(fallback(resize(face, 117), side=156))
        for side in (True, 116, 117.0, 156.0, 234):
            self.assertIsNone(fallback(resize(face, 117), side=side))
        for roi in (
            None,
            face[:117, :117],
            face[:, :, 0],
            face.astype(np.float32),
            face.transpose(2, 0, 1),
        ):
            self.assertIsNone(fallback(roi))

    def test_wrap_and_repeatability(self):
        face = resize(glyph(87), 117)
        original = face.copy()
        first = fallback(face)
        self.assertIsNotNone(first)
        self.assertEqual(first, fallback(face))
        self.assertTrue(np.array_equal(original, face))
        self.assertEqual(error(179, -179), 2)


if __name__ == "__main__":
    cv2.setNumThreads(1)
    cv2.ocl.setUseOpenCL(False)
    unittest.main()
