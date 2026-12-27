"""Independent, fixed-layout confirmation of a single nine on the scooter HUD.

The input must be an unscaled, native grayscale gauge from a verified ride.
A positive shape check conveys no traffic clearance, stationarity or throttle
authority. Existing speed transition and source checks still apply.
"""

from __future__ import annotations

import cv2
import numpy as np

from . import black_russia_gauge as gauge


def _outline(mask):
    """Get the only foreground component and the only enclosed background."""
    count, _, foreground, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if count != 2:
        return None
    count, labels, background, _ = cv2.connectedComponentsWithStats(1 - mask, connectivity=4)
    if count != 3:
        return None
    # One component touches the frame. Select the other without relying on
    # the order in which OpenCV assigned labels.
    hole = 2 if labels[0, 0] == 1 else 1
    return tuple(map(int, foreground[1])), tuple(map(int, background[hole]))


def _single_nine(gray):
    # Test the entire field before examining any local strokes. In particular,
    # never crop out the leading digit or recenter the survivor of an occlusion.
    opaque = np.uint8(gray == 253)
    area = cv2.countNonZero(opaque)
    if not 290 <= area <= 305:
        return False
    core = _outline(opaque)
    if core is None:
        return False
    box, hole = core
    if not (
        box[:4] == (30, 9, 20, 25)
        and hole[:3] == (37, 13, 8)
        and hole[3] in (6, 7)
        and 39 <= hole[4] <= 46
    ):
        return False
    # Short upper loop, open left waist, right stem and return to the left.
    # An eight with an artificially opened lower loop must still fail.
    if not (
        50 <= opaque[9:13, 30:50].sum() <= 58
        and not opaque[23:26, 30:38].any()
        and 14 <= opaque[23:26, 39:50].sum() <= 18
        and 28 <= opaque[29:34, 30:38].sum() <= 34
        and opaque[29:34, 45:50].sum() <= 5
    ):
        return False
    # The antialiased boundary must grow while the same upper hole shrinks.
    edge = _outline(np.uint8(gray >= 250))
    if edge is None:
        return False
    outer, inner = edge
    return (
        outer[:2] == (30, 9)
        and outer[2] in (20, 21)
        and outer[3] == 25
        and 300 <= outer[4] <= 342
        and 4 <= outer[4] - area <= 42
        and inner[0] in (37, 38)
        and inner[1] in (13, 14)
        and inner[2] in (7, 8)
        and inner[3] in (5, 6)
        and 28 <= inner[4] < hole[4]
    )


def read_nine(gray: np.ndarray) -> int | None:
    """Return only 9 or None. Never supersede a competing standard glyph.

    For secondary evidence only. A caller must separately establish that this
    is the current native 40 x 80 dial and retain all discontinuity checks.
    """
    if not (
        isinstance(gray, np.ndarray)
        and gray.dtype == np.uint8
        and gray.shape == (40, 80)
        and gray.max() == 253
        and _single_nine(gray)
    ):
        return None
    # The standard reader reports None on conflicts, just like missing ink.
    # Probe its individual thresholds, including the bright-background pass.
    small = cv2.resize(gray, (40, 20), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((540, 960, 3), np.uint8)
    for threshold in gauge.THRESHOLDS + gauge.SNOW:
        canvas[465:485, 460:500] = np.uint8(small[:, :, None] >= threshold) * 255
        try:
            value, _, _ = gauge._read_image(canvas)
        except (ValueError, OSError, KeyError, TypeError, cv2.error):
            # Missing or unverified standard templates cannot rule out a
            # competing reading. Do not ignore a failed conflict check.
            return None
        if value is not None and value != 9:
            return None
    return 9
