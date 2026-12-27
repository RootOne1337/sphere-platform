"""One local radar measurement over blue sky or a sky/shadow boundary.

No global acquisition, history, clock, motion decision or input. Only use
an original BGR crop and a fresh, independently verified local seed.
"""

from __future__ import annotations

import math
from numbers import Real

import cv2
import numpy as np

from . import black_russia_field as field
from .black_russia_alignment import _require_unique, _verify_bands
from .black_russia_localizer import CLEAN, ORIGIN, PXM, require_two_axes
from .black_russia_radar import Uncertain, wrap


def _plane(values, keep):
    return (values - values[keep].mean()) * keep, keep.astype(np.float32)


def _gain(luma, tint, valid):
    # The neutral map adds equally to R and G. Estimate the background step
    # from two-pixel pairs straddling a colour edge, before consulting the map.
    samples = []
    for axis in (0, 1):
        other = np.roll(tint, 2, axis)
        delta = other - tint
        crosses = ((tint <= -5) & (other >= -3)) | ((other <= -5) & (tint >= -3))
        # CLEAN excludes the outer rim, including all wrapped pairs.
        pairs = valid & np.roll(valid, 2, axis) & crosses & (abs(delta) >= 5)
        samples.append((luma - np.roll(luma, 2, axis))[pairs] / delta[pairs])
    ratios = np.concatenate(samples)
    if len(ratios) < 160:
        raise Uncertain("sky_boundary")
    gain = float(np.median(ratios))
    if not 3 <= gain <= 9:
        raise Uncertain("sky_gain")
    return gain


def _signals(roi):
    b, g, r = cv2.split(roi.astype(np.float32))
    luma = (b + g + r) / 3
    tint = r - g
    valid = CLEAN & (b - g >= 6) & (b - g <= 32) & (abs(tint) <= 12) & (g >= 26) & (g <= 151)

    def interior(mask):
        return cv2.erode(np.uint8(mask), np.ones((5, 5), np.uint8)) > 0

    sky = interior(valid & (tint <= -5))
    sky_count = int(sky.sum())
    if sky_count < 9000:
        raise Uncertain("sky_support")
    shadow = interior(valid & (tint >= -3))
    shadow_count = int(shadow.sum())
    if shadow_count < 9000:
        # A substantial second region cannot be ignored just because it
        # fell a few pixels short of the independent support requirement.
        if sky_count < max(14500, 3 * shadow_count) or luma[sky].std() < 12:
            raise Uncertain("sky_support")
        return _plane(luma, sky), ()

    # Large regions on both sides must corroborate the same pose. Never
    # retry a rejected two-region observation on just the better region.
    if (
        min(luma[sky].std(), luma[shadow].std()) < 9
        or np.median(luma[sky]) - np.median(luma[shadow]) < 30
    ):
        raise Uncertain("sky_contrast")
    gain = _gain(luma, tint, valid)
    return _plane(luma + gain * tint, interior(valid)), (
        _plane(luma, shadow),
        _plane(luma, sky),
    )


def _seed(xy, yaw):
    x, y = np.asarray(xy) - field.offset(yaw)
    return 0.0, yaw, ORIGIN + PXM * x, ORIGIN - PXM * y, 0.0


def _raw_edges(roi, raster, xy, yaw, pose):
    require_two_axes(roi)
    row, score, start = field.refine_field(roi, raster, _seed(xy, yaw), signal=field.signal0)
    _, angle, u, v, _ = row
    here = np.array([(u - ORIGIN) / PXM, (ORIGIN - v) / PXM]) + field.offset(angle)
    if not (
        0.67 <= score <= 1.001
        and score >= start - 0.04
        and math.dist(here, pose.xy) <= 0.42
        and abs(wrap(angle - pose.yaw)) <= 0.52
    ):
        raise Uncertain("sky_disagreement")


def _check_region(roi, raster, xy, yaw, pose, data, seed, patch):
    # Score the uncorrected pixels of each region at the exact proposed
    # pose. Separate optima must not be averaged into a plausible solution.
    image, mask = data
    projected = patch * mask
    projected -= mask * (projected.sum() / mask.sum())
    denom = max(1.0, np.linalg.norm(image) * np.linalg.norm(projected))
    luma = float((projected * image).sum() / denom)

    def signal(_):
        return data

    require_two_axes(roi, signal=signal)
    _, _, initial = field.refine_field(roi, raster, seed, iterations=1, signal=signal)
    if not (0.89 <= luma <= 1.001 and 0.87 <= initial <= 1.001):
        raise Uncertain("sky_region")
    _verify_bands(roi, raster, xy, yaw, pose, signal)
    _require_unique(raster, pose, data, pad=17)


def sky_fit(roi, raster, xy, yaw) -> field.Pose:
    """Check a local in-motion seed or raise Uncertain.

    Returned scores belong to the selected sky signal. Keep the source
    distinct from ordinary registration. This function cannot detect a
    replayed frame, confirm an earlier pose or authorize another step.
    """
    if not (isinstance(roi, np.ndarray) and roi.shape == (234, 234, 3) and roi.dtype == np.uint8):
        raise Uncertain("radar_shape")
    if not (
        isinstance(raster, np.ndarray)
        and raster.shape == (2 * ORIGIN, 2 * ORIGIN)
        and raster.dtype == np.uint8
        and (isinstance(xy, (tuple, list)) or isinstance(xy, np.ndarray) and xy.ndim == 1)
        and len(xy) == 2
        and all(isinstance(v, Real) and not isinstance(v, bool) for v in (*xy, yaw))
        and all(-3400 < v < 3400 for v in xy)
        and -180 <= yaw <= 180
    ):
        raise Uncertain("sky_seed")
    xy = np.asarray(xy, dtype=float)
    yaw = float(yaw)
    clean, regions = _signals(roi)

    def signal(_):
        return clean

    require_two_axes(roi, signal=signal)
    p = field._fit(roi, raster, xy, yaw, False, signal)
    if not (
        not p.broad
        and math.isfinite(p.arrow)
        and 0.89 <= p.luma <= 1.001
        and 0.87 <= p.detail <= 1.001
        and math.dist(p.xy, xy) <= 1.40
        and abs(wrap(p.yaw - yaw)) <= 1.55
    ):
        raise Uncertain("sky_quality")
    _raw_edges(roi, raster, xy, yaw, p)
    _verify_bands(roi, raster, xy, yaw, p, signal)
    _require_unique(raster, p, clean, pad=17)
    if regions:
        seed = _seed(p.xy, p.yaw)
        _, angle, u, v, _ = seed
        mat = cv2.getRotationMatrix2D((float(u), float(v)), 90 - angle, 2)
        mat[:, 2] += [116 - u, 116 - v]
        patch = cv2.warpAffine(raster, mat, (234, 234)).astype(np.float32)
        for data in regions:
            _check_region(roi, raster, xy, yaw, p, data, seed, patch)
    return p
