"""On-demand HUD measurements, native 1920x1080 builds 1641 and 1643.

No inputs, network or file operations. Speed is in km/h. A missing reading is
not a stationary observation. A short straight GPS line is a secondary cue.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from .route_hud_profile import _read_image

THRESHOLDS = (175, 184, 190, 196, 202, 208, 214, 220, 226, 232)
SNOW = (235, 237, 239, 241, 243, 245, 247)


def speed(gray: np.ndarray, *, native=None) -> int | None:
    if not isinstance(gray, np.ndarray) or gray.dtype != np.uint8 or gray.shape != (40, 80):
        return None
    canvas = np.zeros((540, 960, 3), np.uint8)
    small = cv2.resize(gray, (40, 20), interpolation=cv2.INTER_AREA)
    matches = []
    for threshold in THRESHOLDS:
        canvas[465:485, 460:500] = np.uint8(small[:, :, None] >= threshold) * 255
        value, _, _ = _read_image(canvas)
        if value is not None:
            if matches and matches[-1] != value:
                return None
            matches.append(int(value))
    if len(matches) >= 2:
        return matches[0]
    # The winter dial is translucent. Over snow the entire background can
    # exceed 232. Use fresh glyphs only, with stricter support than normal.
    # A conflict at any threshold vetoes this frame, including a partial
    # reading of a two-digit speed as a single digit.
    if small.mean() < 166 or small.max() < 246:
        return None
    quality = []
    for threshold in SNOW:
        canvas[465:485, 460:500] = np.uint8(small[:, :, None] >= threshold) * 255
        value, score, _ = _read_image(canvas)
        if value is not None:
            if matches and matches[-1] != value:
                return None
            matches.append(int(value))
            quality.append(score)
    if len(quality) >= 3 and sum(q >= 86 for q in quality) >= 2 and max(quality) >= 89:
        return matches[0]
    if native is None:
        return None
    candidate = native(gray)
    if type(candidate) is not int or not 0 <= candidate <= 36:
        return None
    return candidate if not matches or matches[0] == candidate else None


def read_frame(frame: np.ndarray) -> int | None:
    if (
        not isinstance(frame, np.ndarray)
        or frame.shape != (1080, 1920, 3)
        or frame.dtype != np.uint8
    ):
        return None
    b, g, r = cv2.split(frame[930:970, 920:1000].astype(np.uint16))
    return speed(((b * 29 + g * 150 + r * 77 + 128) >> 8).astype(np.uint8))


def line(radar: np.ndarray) -> tuple[float, float] | None:
    """Return degrees to screen right and signed right offset in metres.

    Fit only a continuous narrow magenta segment over most of the front
    half of the radar. Ignore branches, bends, blips, arrows and shallow fits.
    """
    if not isinstance(radar, np.ndarray) or radar.dtype != np.uint8 or radar.shape != (234, 234, 3):
        return None
    b, g, r = cv2.split(radar.astype(np.int16))
    hits = (b - g > 70) & (r - g > 60) & (b > 135) & (r > 125) & (abs(b - r) < 36)
    samples = []
    for y in range(18, 96, 2):
        x = np.flatnonzero(hits[y])
        if 4 <= len(x) <= 10 and np.ptp(x) <= 10:
            samples.append([116 - y, float(x.mean() - 116)])
    if len(samples) < 19:
        return None
    a, b = np.array(samples).T
    if np.ptp(a) < 43 or np.max(np.abs(np.diff(a))) > 12:
        return None
    k, d = np.polyfit(a, b, 1)
    if abs(k) > 0.34 or abs(d) > 14 or np.percentile(abs(k * a + d - b), 90) > 1.3:
        return None
    return round(math.degrees(math.atan(k)), 2), round(d / 1.024, 2)
