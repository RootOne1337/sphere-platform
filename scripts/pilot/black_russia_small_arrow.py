"""Passive low-resolution arrow recovery for an offline radar experiment.

The caller supplies normalized BGR pixels. This file has no input backend,
calibration files, heading history, localizer, game access or control API.
Requires numpy and OpenCV. Only 234 -> 117/156 -> 234 grids are supported.
"""

import math
from functools import lru_cache

import cv2
import numpy as np


def wrap(a):
    return float((a + 180.0) % 360.0 - 180.0)


def plane(start, stop):
    r = np.arange(start, stop, dtype=np.float32) - 115.5
    return r - 1j * r[:, None]


_Z = plane(96, 136)
_D = abs(_Z)
_REF = plane(90, 138)
_ANGLES = np.arange(-12, 13)


@lru_cache(maxsize=2)
def _bank(side):
    # Analytic two-tone wedge with a V-shaped base. The foreground measurement
    # is R-B. Use the same pixel grid for the two resampling operations.
    size = side * 48 // 234
    table = []
    edges = []
    for degree in range(360):
        z = _REF * np.exp(np.complex64(-1j * math.radians(degree)))
        x = z.real
        y = z.imag - 0.5
        a = np.abs(y)
        side_margin = np.where(y > 0, 6.66 - 0.476 * x, 6.58 - 0.501 * x) - a
        back = x + 8.94 + 0.5 * a
        margin = np.minimum(np.minimum(side_margin, back), np.minimum(x + 14.28, 11.38 - x))
        rb = np.clip(0.5 + margin / 0.8, 0, 1) * (159 - 25 * np.clip(0.4 + y / 0.56, 0, 1))
        reduced = cv2.resize(rb, (size, size), interpolation=cv2.INTER_AREA)
        table.append(cv2.resize(reduced, (48, 48), interpolation=cv2.INTER_LINEAR)[6:46, 6:46])
        seam = 220 - 44 * np.clip(0.4 + y / 0.56, 0, 1)
        reduced = cv2.resize(seam, (size, size), interpolation=cv2.INTER_AREA)
        edges.append(cv2.resize(reduced, (48, 48), interpolation=cv2.INTER_LINEAR)[6:46, 6:46])
    return np.asarray(table), np.asarray(edges)


def _fit(roi, side):
    p = roi[96:136, 96:136].astype(np.int16)
    bright = np.abs(p - (96, 220, 255)).max(2) <= 5
    dark = np.abs(p - (77, 176, 211)).max(2) <= 5
    anchor = dark & (_D < 17)
    if anchor.sum() < 30:
        return None
    # The dark half has a stable centroid even when a bright route line
    # merges with the tip after resizing. It picks a narrow search sector.
    centre = _Z[anchor].mean()
    seed = wrap(math.degrees(math.atan2(centre.imag, centre.real)) - 130)
    a0 = round(seed)
    candidates = (_ANGLES + a0) % 360
    z = _Z * np.exp(np.complex64(-1j * math.radians(seed)))
    x = z.real
    y = z.imag - 0.5
    # Compare only the two sloping edges. Their independent fits must agree.
    # Do not let a single occluded or merged yellow pixel control the result.
    roi_band = (x > -10.5) & (x < 8.5) & (np.abs(np.abs(y) + 0.488 * x - 6.62) < 3.15)
    rb = p[:, :, 2] - p[:, :, 0]
    table, edges = _bank(side)
    delta = table[candidates][:, roi_band] - rb[roi_band]
    loss = np.minimum(delta**2, 2400.0)

    def estimate(mask):
        cost = loss[:, mask].mean(axis=1)
        idx = int(np.argmin(cost))
        corr = 0
        # A local parabola interpolates the integer-angle costs.
        if 0 < idx < len(cost) - 1:
            left, mid, right = cost[idx - 1 : idx + 2]
            corr = (left - right) / max(1e-5, 2 * (left + right - 2 * mid))
        return wrap(a0 + int(_ANGLES[idx]) + corr), np.sqrt(cost[idx])

    angle, error = estimate(slice(None))
    left, err1 = estimate(y[roi_band] < 0)
    right, err2 = estimate(y[roi_band] >= 0)
    z = _Z * np.exp(np.complex64(-1j * math.radians(angle)))
    x, y = z.real, z.imag - 0.5
    model = table[round(angle) % 360]
    # Independent G-channel check across the two-tone central seam.
    seam = (abs(x) < 5.4) & (abs(y) < 2.7)
    line_error = abs(p[:, :, 1] - edges[round(angle) % 360])[seam]
    seam_peak = line_error.max()
    seam_mean = line_error.mean()
    missing = np.maximum(0, model - rb)
    excess = np.maximum(0, rb - model)
    inside = model > 125
    conflict = np.count_nonzero(((y > 1.0) & bright | (y < -1.0) & dark) & inside)
    # Additional dark cores outside the main glyph invalidate the tile.
    others = cv2.inRange(roi, (72, 171, 206), (82, 181, 216))
    others[96:136, 96:136][_D <= 18] = 0
    extra = np.count_nonzero(others[73:161, 73:161])
    if cv2.countNonZero(others) >= 15:
        areas = cv2.connectedComponentsWithStats(others)[2][1:, 4]
        if np.any(areas >= 15):
            return None
    return dict(
        angle=angle,
        dark=anchor.sum(),
        centre=abs(centre),
        seed=abs(wrap(angle - seed)),
        fit=error,
        each=max(err1, err2),
        split=abs(wrap(right - left)),
        missing=missing[model > 30].sum(),
        missing_core=missing[inside].sum(),
        worst=missing[inside].max(),
        area=bright[inside].sum(),
        dark_in=dark[inside].sum(),
        bad=conflict,
        extra=extra,
        seam_peak=seam_peak,
        seam_mean=seam_mean,
        notch=excess[(x < -10.7) & (x > -13.6) & (np.abs(y) < 2.5)].mean(),
    )


def _resampling(roi, side):
    # Reconstruct each low-resolution sample from the adjacent pairs of
    # interpolated samples. The pixel grid is fixed, up to 8-bit rounding.
    a = roi[90:144, 90:144].astype(np.int16)

    def score(a):
        if side == 117:
            e = 3 * (a[2:-2:2] - a[3:-1:2]) - a[1:-3:2] + a[4::2]
        else:
            e = 5 * (a[3:-3:3] + a[5:-1:3]) - a[2:-4:3] - a[6::3] - 8 * a[4:-2:3]
        return np.max(abs(e)) <= (4 if side == 117 else 12)

    return score(a) and score(a.transpose(1, 0, 2))


def _accept(d, side):
    if d is None:
        return False
    if side == 117:
        if not (56 <= d["dark"] <= 77 and 48 <= d["area"] <= 71 and 56 <= d["dark_in"] <= 76):
            return False
    elif side == 156:
        if not (67 <= d["dark"] <= 91 and 64 <= d["area"] <= 87 and 67 <= d["dark_in"] <= 90):
            return False
    else:
        return False
    return (
        5.4 <= d["centre"] <= 6.95
        and d["seed"] <= 5
        and d["fit"] <= 21
        and d["each"] <= 27
        and d["split"] <= 2
        and d["missing"] < 1900
        and d["missing_core"] <= 440
        and d["worst"] <= 70
        and d["bad"] <= 1
        and d["extra"] < 10
        and d["notch"] <= 12
        and d["seam_mean"] <= 2.4
        and d["seam_peak"] <= 35
    )


def fallback(roi, *, side=117):
    """Return camera-relative degrees or None on uncertainty.

    For offline use only, after mini_angle raised ambiguous_hud_arrow.
    Input is the normalized uint8 BGR 234x234 crop. side is the preceding
    117 or 156 pixel intermediate size. Zero is screen right, +90 is up.
    No acceptance here verifies the map, the scene or the player's motion.
    """
    if (
        type(side) is not int
        or side not in (117, 156)
        or not isinstance(roi, np.ndarray)
        or roi.shape != (234, 234, 3)
        or roi.dtype != np.uint8
        or not _resampling(roi, side)
    ):
        return None
    d = _fit(roi, side)
    return d["angle"] if _accept(d, side) else None
