"""Confirm a displayed zero on one native scooter speed crop.

This is auxiliary visual evidence only. A zero can appear while the vehicle
is moving or the pedal is active. The caller must separately verify freshness,
control release, stable position and all existing eligibility checks.
"""

from __future__ import annotations

import cv2
import numpy as np

from . import black_russia_gauge as gauge
from .black_russia_gauge_check import _outline


def _isolated(gray):
    # Check all 80 columns before measuring the fixed centre. A clipped or
    # shifted two-digit value must never be recentered into a plausible zero.
    outside = gray >= 250
    outside[9:34, 30:50] = False
    glare = gray > 253
    if not outside.any():
        return not glare.any()
    if not glare.any():
        # A thin antialiased edge can extend one column past the opaque body.
        x, y, w, h = cv2.boundingRect(np.uint8(outside))
        return (
            x in (29, 50) and w == 1 and 9 <= y <= 34 - h and h <= 5 and gray[outside].max() < 253
        )
    # A small snow flare with a dimmer halo can cross the boundary. Reject
    # broad, remote, uniformly saturated or widely scattered marks.
    if not (outside & glare).any() or np.count_nonzero(glare) > 8:
        return False
    noise = outside | glare
    x, y, w, h = cv2.boundingRect(np.uint8(noise))
    return (
        26 <= x <= 54 - w
        and 5 <= y <= 40 - h
        and w <= 7
        and h <= 7
        and np.count_nonzero(noise) <= 14
        and gray[outside].min() <= 252
    )


def _ring(gray):
    count = np.count_nonzero(gray == 253)
    if not 277 <= count <= 294 or not _isolated(gray):
        return False
    # Match the topology and slant of the single italic numeral. Neither
    # the bounding box nor the central hole may move to another digit.
    centre = np.zeros_like(gray)
    centre[9:34, 30:50] = gray[9:34, 30:50]
    ink = np.uint8(centre == 253)
    core = _outline(ink)
    if core is None:
        return False
    box, hole = core
    if not (
        box[:4] == (30, 9, 20, 25)
        and 277 <= box[4] <= 289
        and hole[:4] == (36, 13, 9, 16)
        and 115 <= hole[4] <= 118
        and 46 <= ink[9:13].sum() <= 51
        and 43 <= ink[30:34].sum() <= 46
        and 15 <= ink[9:13, 30:40].sum() <= 17
        and 28 <= ink[30:34, 30:40].sum() <= 30
        and ink[19:24, 32:35].all()
        and ink[19:24, 45:48].all()
        and 50 <= ink[19:24].sum() <= 54
    ):
        return False
    # A lower threshold must thicken this same ring and shrink its hole.
    edge = np.uint8(centre >= 250)
    if edge[17:26, 37:43].any():
        return False
    detail = _outline(edge)
    if detail is None:
        return False
    outer, inner = detail
    return (
        outer[:4] == box[:4]
        and 7 <= outer[4] - box[4] <= 26
        and inner[0] == 36
        and inner[1] in (13, 14)
        and inner[2] == 9
        and inner[3] in (15, 16)
        and 1 <= hole[4] - inner[4] <= 10
    )


def zero_digit(gray: np.ndarray) -> bool:
    """Check one unscaled uint8 40 x 80 frame. False includes all unknowns."""
    if not isinstance(gray, np.ndarray) or gray.dtype != np.uint8 or gray.shape != (40, 80):
        return False
    if not _ring(gray):
        return False
    # speed() can return None both for missing evidence and for disagreement.
    # Require every available reading, including the snow pass, to permit zero.
    small = cv2.resize(gray, (40, 20), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((540, 960, 3), np.uint8)
    for threshold in gauge.THRESHOLDS + gauge.SNOW:
        canvas[465:485, 460:500] = np.uint8(small[:, :, None] >= threshold) * 255
        try:
            value, _, _ = gauge._read_image(canvas)
        except (ValueError, KeyError, TypeError, OSError, cv2.error):
            return False
        if value is not None and (type(value) not in (int, float) or value != 0):
            return False
    return True
