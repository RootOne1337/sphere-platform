"""Visual displacement from a fixed-size 1641 radar, independent of the full map fit.

Angles use world convention (east is zero, north is positive). A positive
counter-clockwise rotation of the radar implies a clockwise camera turn.
No position or direction is inferred from blank/repetitive matches.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np


class Uncertain(Exception):
    """Stop moving and obtain another independent map fix."""


def wrap(angle):
    return float((angle + 180) % 360 - 180)


def rotation(angle):
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s], [s, c]])


@dataclass(frozen=True)
class Shift:
    angle: float
    translation: tuple[float, float]
    score: float
    separation: float

    def apply(self, xy, yaw, *, pixels_per_meter):
        if not math.isfinite(pixels_per_meter) or not 0.9 <= pixels_per_meter <= 1.3:
            raise Uncertain("uncalibrated_scale")
        heading = wrap(yaw - self.angle)
        delta = rotation(heading - 90) @ -np.array(self.translation) / pixels_per_meter
        if not np.all(np.isfinite(delta)) or not np.isfinite(heading):
            raise Uncertain("nonfinite_transform")
        return tuple(np.add(xy, delta).tolist()), heading


SIDE = 234
CENTER = (116.0, 116.0)
yy, xx = np.indices((SIDE, SIDE), dtype=np.float32) - 116
RADIUS = np.hypot(xx, yy)
CLEAN = (RADIUS < 102) & (RADIUS > 19) & (np.hypot(xx - 100, yy - 60) > 44)


def tile(frame):
    if frame.shape != (1080, 1920, 3) or frame.dtype != np.uint8:
        raise Uncertain("resolution")
    return frame[43:277, 43:277]


def mini_angle(roi):
    """Small player glyph relative to the camera. Bearings are never read from text."""
    if roi.shape != (SIDE, SIDE, 3) or roi.dtype != np.uint8:
        raise Uncertain("radar_shape")
    h, s, v = cv2.split(cv2.cvtColor(roi[73:161, 73:161], cv2.COLOR_BGR2HSV))
    mask = np.uint8((h > 14) & (h < 34) & (s > 100) & (v > 156))
    matches = []
    for arrow in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        if not 127 <= cv2.contourArea(arrow) < 880 or len(cv2.convexHull(arrow)) < 4:
            continue
        try:
            defects = cv2.convexityDefects(arrow, cv2.convexHull(arrow, returnPoints=False))
        except cv2.error:
            continue
        if defects is None:
            continue
        left, right, notch, depth = max(defects[:, 0], key=lambda t: t[3])
        wings = arrow[[left, right], 0].astype(float)
        hull = cv2.convexHull(arrow)[:, 0].astype(float)
        tip = hull[np.linalg.norm(hull - arrow[notch, 0], axis=1).argmax()]
        vec = tip - wings.mean(0)
        if not (
            19 < np.linalg.norm(vec) < 30
            and 17 < np.linalg.norm(wings[0] - wings[1]) < 29
            and 3.3 < depth / 256 < 8
        ):
            continue
        if np.linalg.norm(0.53 * tip + 0.47 * wings.mean(0) - 43) > 4:
            continue
        matches.append(math.degrees(math.atan2(-vec[1], vec[0])))
    if len(matches) != 1:
        raise Uncertain("ambiguous_hud_arrow")
    return matches[0]


def texture(im):
    if im.shape != (SIDE, SIDE, 3) or im.dtype != np.uint8:
        raise Uncertain("radar_shape")
    b, g, r = cv2.split(im.astype(np.float32))
    # Grey-blue cartography only. Suppress fixed rings, the player, health,
    # saturated POIs, the green shield and low-grayscale server labels.
    valid = np.float32(
        (b - g > 4) & (b - g < 40) & (abs(r - g) < 12) & CLEAN & (g < 184) & (g > 44)
    )
    val = np.clip((b + g + r) / 3, 55, 175)

    def blur(a):
        return cv2.GaussianBlur(a, (9, 9), 1.85)

    weights = blur(valid)
    keep = weights > 0.74
    if np.count_nonzero(keep) < 4400:
        raise Uncertain("too_little_map")
    a = blur(val * valid) / (weights + 1e-4)
    dx = cv2.Sobel(a, cv2.CV_32F, 1, 0, ksize=3)
    dy = cv2.Sobel(a, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.clip(cv2.magnitude(dx, dy), 0, 100)
    z = np.float32((mag - 12) * keep)
    if z.std() < 5.2 or np.count_nonzero((mag > 22) & keep) < 280:
        raise Uncertain("weak_structure")
    return z


def _peak(z, x, y):
    if x <= 0 or x >= z.shape[1] - 1:
        return 0.0
    left, center, right = z[y, x - 1 : x + 2]
    return float(0.5 * (left - right) / (left + right - 2 * center + 1e-7))


def _test(a, b, angle, m):
    matrix = cv2.getRotationMatrix2D(CENTER, angle, 1)
    rotated = cv2.warpAffine(a, matrix, (SIDE, SIDE))
    z = cv2.matchTemplate(b, rotated[m:-m, m:-m], cv2.TM_CCORR_NORMED)
    _, value, _, (x, y) = cv2.minMaxLoc(z)
    dx = x + _peak(z, x, y) - m
    dy = m - y - _peak(z.T, y, x)
    z[max(y - 4, 0) : y + 5, max(x - 4, 0) : x + 5] = -1
    return value, float(angle), dx, dy, float(z.max())


def register(src, dst, prior=0.0, span=26.0, limit=15):
    """Restricted search with a runner-up peak test, never a fallback to zero displacement."""
    if not math.isfinite(prior) or not 8 <= span <= 180 or not 10 <= limit <= 25:
        raise ValueError("invalid radar search bounds")
    a, b = texture(src), texture(dst)
    trials = [_test(a, b, float(th), limit) for th in np.arange(prior - span, prior + span + 1, 3)]
    coarse = max(trials)
    best = max(
        _test(a, b, float(th), limit) for th in np.arange(coarse[1] - 2, coarse[1] + 2.1, 0.24)
    )
    val, ang, dx, dy, other = best
    alt = max(
        [other]
        + [
            v
            for v, t, x, y, _ in trials
            if abs(wrap(t - ang)) > 8 or math.hypot(x - dx, y - dy) > 5
        ]
    )
    if val < 0.51 or val - alt < 0.031:
        raise Uncertain("ambiguous_alignment")
    if abs(wrap(ang - prior)) > span - 1 or max(abs(dx), abs(dy)) >= limit - 1:
        raise Uncertain("outside_search")
    return Shift(wrap(ang), (dx, dy), val, val - alt)
