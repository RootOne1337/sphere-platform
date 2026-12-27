"""Passive local atlas refinement under a strongly tinted translucent game HUD.

This is a measurement only. Supply a trusted local prediction and the native
unscaled BGR crop after ordinary in-motion registration failed. A successful
fit cannot authenticate the previous observation, timestamps or movement.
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


def _check(roi, raster, xy, yaw):
    if not (
        isinstance(roi, np.ndarray)
        and roi.shape == (234, 234, 3)
        and roi.dtype == np.uint8
        and isinstance(raster, np.ndarray)
        and raster.shape == (2 * ORIGIN, 2 * ORIGIN)
        and raster.dtype == np.uint8
    ):
        raise Uncertain("snow_shape")
    if not (
        (isinstance(xy, (tuple, list)) or isinstance(xy, np.ndarray) and xy.ndim == 1)
        and len(xy) == 2
        and all(isinstance(z, Real) and not isinstance(z, bool) for z in (*xy, yaw))
        and all(-3400 < z < 3400 for z in xy)
        and -180 <= yaw <= 180
    ):
        raise Uncertain("snow_seed")


def _plane(a, keep):
    return (a - a[keep].mean()) * keep, keep.astype(np.float32)


def _signals(roi):
    """Choose one mask before seeing any atlas pixels or candidate scores."""
    b, g, r = cv2.split(roi.astype(np.float32))
    u, v = b - g, r - g
    search = CLEAN & (abs(u) <= 40) & (abs(v) <= 28) & (g >= 18) & (g < 150)
    if search.sum() < 16000:
        raise Uncertain("snow_support")
    keys = (b[search] * 65536 + g[search] * 256 + r[search]).astype(np.int32)
    values, counts = np.unique(keys, return_counts=True)
    i = int(counts.argmax())
    if counts[i] < 1500 or np.count_nonzero(counts >= 0.90 * counts[i]) != 1:
        raise Uncertain("snow_background")
    bgr = int(values[i])
    green = (bgr >> 8) & 255
    blue = (bgr >> 16) - green
    red = (bgr & 255) - green
    if max(abs(blue), abs(red)) < 8:
        raise Uncertain("snow_tint")
    # A road or building can be bluer than the neutral terrain. Coarse UI
    # icons are nearly achromatic. Keep the two signed channel differences.
    raw = (
        CLEAN
        & (g >= green - 11)
        & (g <= green + 104)
        & (v >= red - 4)
        & (v <= red + 6)
        & (u >= blue - 4)
        & (u <= blue + 14)
        & ((abs(u) >= 3) | (abs(v) >= 3))
    )
    inside = cv2.erode(raw.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    a = (b + g + r) / 3
    if inside.sum() < 14500:
        raise Uncertain("snow_coverage")
    clean = _plane(a, inside)
    if clean[0].ravel() @ clean[0].ravel() < 14500 * 10**2:
        raise Uncertain("snow_energy")
    return clean, raw, a, u


def _seed(xy, yaw):
    x, y = xy - field.offset(yaw)
    return 0.0, yaw, ORIGIN + x * PXM, ORIGIN - y * PXM, 0.0


def _patch(raster, pose):
    _, theta, u, v, _ = _seed(np.asarray(pose.xy), pose.yaw)
    mat = cv2.getRotationMatrix2D((float(u), float(v)), 90 - theta, 2)
    mat[:, 2] += [116 - u, 116 - v]
    return cv2.warpAffine(raster, mat, (234, 234)).astype(np.float32)


def _directions(a, patch, raw):
    # For every combination of x, y and yaw, compare measured derivatives
    # with those of the atlas. Four pixels of margin keep the entire support
    # of the blur and derivative operators away from all masked boundaries.
    keep = cv2.erode(raw.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    if keep.sum() < 7500:
        raise Uncertain("snow_interior")
    y, x = np.nonzero(keep)

    def design(z):
        blur = cv2.GaussianBlur(z, (7, 7), 1.2)
        gx = cv2.Sobel(blur, cv2.CV_32F, 1, 0, scale=0.125)[keep]
        gy = cv2.Sobel(blur, cv2.CV_32F, 0, 1, scale=0.125)[keep]
        return np.stack((gx, gy, (gx * (y - 116) - gy * (x - 116)) / 82))

    measured, expected = design(a), design(patch)
    m, e, c = measured @ measured.T, expected @ expected.T, measured @ expected.T
    se, sm = np.linalg.eigvalsh(e), np.linalg.eigvalsh(m)
    if not (se[0] >= 1000 and se[0] >= 0.015 * se[-1] and sm[0] > 0 and sm[0] >= 0.015 * sm[-1]):
        raise Uncertain("snow_direction")
    gain = math.sqrt(np.trace(m) / np.trace(e))
    # For every vector d, 2<Ad,Bd> must be >= 0.85 times the sum of
    # gain-normalized energies, which also bounds the signed cosine below.
    check = c + c.T - 0.85 * (m / gain + e * gain)
    if not (0.55 <= gain <= 0.90 and np.linalg.eigvalsh(check)[0] > 0):
        raise Uncertain("snow_edges")


def _correlation(a, b):
    x = a - a.mean()
    y = b - b.mean()
    return float((x @ y) / max(1.0, np.linalg.norm(x) * np.linalg.norm(y)))


def _region(roi, raster, seed, pose, a, tint, patch, keep, sparse):
    if keep.sum() < 6000:
        raise Uncertain("snow_region_support")
    target = patch[keep]
    if not (
        target.std() >= 7.5
        and _correlation(a[keep], target) >= 0.89
        and _correlation(tint[keep], target) >= 0.60
    ):
        raise Uncertain("snow_region_signal")
    data = _plane(a, keep)
    # Give each half the same five iterations as the full fit. A short
    # iteration budget can disguise drift along a nearly featureless edge.
    row, detail, start = field.refine_field(roi, raster, seed, iterations=5, signal=lambda _: data)
    _, theta, u, v, _ = row
    here = np.array(((u - ORIGIN) / PXM, (ORIGIN - v) / PXM)) + field.offset(theta)
    _, initial, x, y, _ = seed
    prior = np.array(((x - ORIGIN) / PXM, (ORIGIN - y) / PXM)) + field.offset(initial)
    if not (
        0.76 <= start <= 1.001
        and max(0.88, start - 0.04) <= detail <= 1.001
        # A half cannot silently compensate a displacement of half a HUD
        # pixel even if the other half cancels it in the combined solution.
        and math.dist(here, prior) <= 0.45
        and math.dist(here, pose.xy) <= 0.50
        and abs(wrap(theta - pose.yaw)) <= 0.55
    ):
        raise Uncertain("snow_region_disagreement")
    if sparse and not (
        start >= 0.90
        and detail >= 0.94
        and math.dist(here, pose.xy) <= 0.30
        and abs(wrap(theta - pose.yaw)) <= 0.35
    ):
        raise Uncertain("snow_sparse_region")


def snow_fit(roi, raster, xy, yaw) -> field.Pose:
    """Return one local measurement or raise Uncertain, with no global scan.

    Correlations refer only to the adaptive support. Keep the result distinct
    from ordinary registration. Preserve every independent motion and freshness
    gate and require a subsequent ordinary measurement before another fallback.
    """
    _check(roi, raster, xy, yaw)
    xy = np.asarray(xy, float)
    yaw = float(yaw)
    clean, raw, a, tint = _signals(roi)

    def signal(_):
        return clean

    require_two_axes(roi, signal=signal)
    pose = field._fit(roi, raster, xy, yaw, False, signal)
    sparse = clean[0].ravel() @ clean[0].ravel() < 100 * clean[1].sum()
    if not (
        not pose.broad
        and math.isfinite(pose.arrow)
        and 0.92 <= pose.luma <= 1.001
        # Half a native HUD pixel is 1/(4*PXM) or 0.488 m. Reserve a
        # further 0.138 m for the solver's dependence on its starting pose.
        and 0.90 <= pose.detail <= 1.001
        and math.dist(pose.xy, xy) <= 0.35
        and abs(wrap(pose.yaw - yaw)) <= 0.90
    ):
        raise Uncertain("snow_quality")
    # A large flat area reduces standard deviation even if total contrast
    # energy is sufficient. Demand stronger corroboration on both halves.
    if sparse and not (
        pose.luma >= 0.97 and pose.detail >= 0.96 and abs(wrap(pose.yaw - yaw)) <= 0.50
    ):
        raise Uncertain("snow_sparse_pose")
    patch = _patch(raster, pose)
    _directions(a, patch, raw)
    seed = _seed(xy, yaw)
    x = np.arange(234)
    for half in (x < 116, x > 116):
        _region(roi, raster, seed, pose, a, tint, patch, raw & half, sparse)
    _verify_bands(roi, raster, xy, yaw, pose, signal)
    _require_unique(raster, pose, clean, pad=17)
    return pose
