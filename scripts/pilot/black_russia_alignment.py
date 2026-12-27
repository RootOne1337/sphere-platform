"""Passive local check for a translucent native radar over tinted scenery.

Use once after a failed in-motion fit. No search, global fix, OCR, controller
or device access. A returned pose retains the uncorrected measurement scores.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from numbers import Real

import cv2
import numpy as np

from . import black_russia_field as field
from .black_russia_localizer import ORIGIN, PXM, require_two_axes
from .black_russia_radar import Uncertain, wrap


def _finite(*values):
    return all(isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v) for v in values)


def _motion(prior, ms, previous, speed, rate):
    if not isinstance(previous, Mapping) or not isinstance(prior, field.Pose):
        raise Uncertain("alignment_history")
    t, v, x, y, yaw, heading, turn, off = (
        previous.get(k) for k in ("ms", "v", "x", "y", "yaw", "dir", "turn", "off")
    )
    if not (
        previous.get("source") == "fit"
        and previous.get("meter") == "ocr"
        and previous.get("road") == "watch"
        and not previous.get("glyphs")
        and not previous.get("broad")
        and not prior.broad
        and isinstance(prior.xy, (tuple, list))
        and len(prior.xy) == 2
        and _finite(ms, t, speed, v, rate, x, y, yaw, heading, turn, off)
        and _finite(*prior.xy, prior.yaw, prior.arrow, prior.luma, prior.detail)
        and 0.70 <= prior.luma <= 1.001
        and 0.60 <= prior.detail <= 1.001
        and t >= 0
        and 60 <= ms - t <= 250
        and max(abs(yaw), abs(heading), abs(prior.yaw), abs(prior.arrow)) <= 180
        and 5 <= v <= 45
        and 5 <= speed <= 45
        and abs(speed - v) <= 5
        and abs(rate) <= 12
        and abs(turn) <= 8
        and abs(off) <= 1.6
        and math.dist(prior.xy, (x, y)) <= 0.005
        and abs(wrap(prior.yaw - yaw)) <= 0.02
        and abs(wrap(prior.arrow + 90 - heading)) <= 0.02
        and abs(wrap(prior.yaw - prior.arrow - 90)) <= 6
    ):
        raise Uncertain("alignment_history")
    angle = math.radians(prior.arrow + 90)
    axis = np.array([math.cos(angle), math.sin(angle)])
    dt = (ms - t) * 0.001
    travel = dt * (v + speed) / 2
    # Match the existing local registration seed. Check the measured displacement
    # separately against the speedometer in metres.
    xy = np.asarray(prior.xy) + axis * min(4.0, 0.35 * travel)
    return xy, prior.yaw + rate * dt, axis, travel / 3.6


def _signals(roi):
    raw, mask = field.winter_signal(roi)
    # The same per-channel map intensity survives this fixed projection.
    # Pink sky and dark branches can change both mixed colour and brightness.
    # No atlas pixel, pose or score is used to choose the projection or support.
    b, g, r = cv2.split(roi.astype(np.float32))
    channel = raw - 2 * ((b - g) + (r - g))
    support = cv2.erode(mask, np.ones((5, 5), np.uint8))
    inside = cv2.erode(support, np.ones((7, 7), np.uint8)) > 0
    if support.sum() < 18000 or inside.sum() < 14500:
        raise Uncertain("alignment_coverage")
    clean = (channel - channel[support > 0].mean()) * support

    def noise(a):
        return (a - cv2.GaussianBlur(a, (0, 0), 1.05))[inside].std()

    base = noise(raw)
    if base < 3 or noise(clean) > 0.75 * base:
        raise Uncertain("alignment_no_tint")
    return (raw, mask), (clean, support)


def _verify_bands(roi, raster, xy, yaw, pose, signal):
    x, y = xy - field.offset(yaw)
    seed = np.array([0.0, yaw, ORIGIN + PXM * x, ORIGIN - PXM * y, 0.0])
    wide, score, start = field.refine_field(roi, raster, seed, signal=signal, broad=True)
    _, angle, u, v, _ = wide
    if not np.isfinite([*wide, score, start]).all():
        raise Uncertain("alignment_bands")
    here = np.array([(u - ORIGIN) / PXM, (ORIGIN - v) / PXM]) + field.offset(angle)
    if (
        score < 0.80
        or score < start - 0.04
        or math.dist(here, pose.xy) > 0.50
        or abs(wrap(angle - pose.yaw)) > 0.60
    ):
        raise Uncertain("alignment_bands")


def _require_unique(raster, pose, clean, *, pad=13):
    # A periodic patch can constrain both axes and still fit at several offsets.
    # This window only vetoes ambiguous results. It never relocates the seed.
    x, y = np.asarray(pose.xy) - field.offset(pose.yaw)
    u, v = ORIGIN + PXM * x, ORIGIN - PXM * y
    if type(pad) is not int or not 13 <= pad <= 40:
        raise Uncertain("alignment_window")
    side = 234 + 2 * pad
    mat = cv2.getRotationMatrix2D((float(u), float(v)), 90 - pose.yaw, 2.0)
    mat[:, 2] += [116 + pad - u, 116 + pad - v]
    patch = cv2.warpAffine(raster, mat, (side, side)).astype(np.float32)
    image, mask = clean
    # Noise in the HUD can mimic two axes. Check the visible atlas itself.
    center = patch[pad:-pad, pad:-pad]
    require_two_axes(center, signal=lambda tile: ((tile - 70) * mask, mask))
    scores = cv2.matchTemplate(patch, image, cv2.TM_CCOEFF_NORMED, mask=mask)
    yy, xx = np.indices(scores.shape) - pad
    radius = np.hypot(xx, yy)
    if (
        not np.isfinite(scores).all()
        or scores[pad, pad] < 0.84
        or scores[pad, pad] - scores[radius >= 4].max() < 0.031
        or scores[radius <= 1.5].max() < scores.max()
    ):
        raise Uncertain("alignment_ambiguous")


def recover_alignment(
    roi: np.ndarray,
    raster: np.ndarray,
    prior: field.Pose,
    *,
    reason: str,
    ms: int,
    previous: Mapping,
    speed: float | None,
    rate: float,
) -> field.Pose:
    """Check one failed local update against the immediately preceding fit.

    Caller supplies the primary numeric gauge reading and a fresh session.
    Raise Uncertain on rejection. Keep this source distinct from ordinary
    fits and require a normal fit before any further recovery.
    """
    if reason not in ("low_align", "weak_registration"):
        raise Uncertain("alignment_reason")
    if not (
        isinstance(roi, np.ndarray)
        and isinstance(raster, np.ndarray)
        and raster.dtype == np.uint8
        and raster.shape == (2 * ORIGIN, 2 * ORIGIN)
    ):
        raise Uncertain("alignment_shape")
    xy, yaw, axis, expected = _motion(prior, ms, previous, speed, rate)
    raw, clean = _signals(roi)

    def signal(_):
        return clean

    require_two_axes(roi, signal=signal)
    measured = field._fit(roi, raster, xy, yaw, False, lambda _: raw)
    check = field._fit(roi, raster, xy, yaw, False, signal)
    if not (
        not measured.broad
        and not check.broad
        and measured.luma >= 0.72
        and measured.detail >= 0.55
        and check.luma >= 0.84
        and check.detail >= 0.78
        and math.dist(measured.xy, check.xy) <= 0.50
        and abs(wrap(measured.yaw - check.yaw)) <= 0.60
    ):
        raise Uncertain("alignment_pair")
    delta = np.subtract(measured.xy, prior.xy)
    along = delta @ axis
    if not (
        math.dist(measured.xy, xy) <= 1.1
        and abs(wrap(measured.yaw - yaw)) <= 1.5
        and abs(wrap(measured.arrow - prior.arrow)) <= 4
        and abs(wrap(measured.yaw - measured.arrow - 90)) <= 6
        and along >= 0.15
        and abs(along - expected) <= 0.70
        and abs(delta[0] * axis[1] - delta[1] * axis[0]) <= 0.60
    ):
        raise Uncertain("alignment_motion")
    _verify_bands(roi, raster, xy, yaw, check, signal)
    _require_unique(raster, measured, clean)
    return measured
