"""Short local radar measurement under a blue tinted building facade.

Only use after an ordinary local fit fails. The raw gradients still have to
agree with the colour projection. No candidate search or global fix.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from . import black_russia_field as field
from .black_russia_alignment import _finite, _require_unique, _verify_bands
from .black_russia_localizer import CLEAN, ORIGIN, PXM, require_two_axes
from .black_russia_radar import Uncertain, wrap


@dataclass(frozen=True)
class FacadePose(field.Pose):
    """Preserve the alternative measurement in telemetry for auditing."""

    raw_gradient: float = 0.0


def facade_signal(roi):
    """Suppress background brightness without consulting the world atlas."""
    if not (isinstance(roi, np.ndarray) and roi.shape == (234, 234, 3) and roi.dtype == np.uint8):
        raise Uncertain("facade_shape")
    b, g, r = cv2.split(roi.astype(np.float32))
    inside = (b - g >= 6) & (b - g <= 32) & (abs(r - g) <= 7) & (g >= 26) & (g <= 151) & CLEAN
    mask = cv2.erode(inside.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    # In a partially transparent grey map, (B-G) and (R-G) cancel
    # the grey layer. Fixed coefficients come from the stationary view.
    corrected = (b + g + r) / 3 - 3 * (b - g) + 2 * (r - g)
    if mask.sum() < 14300 or corrected[mask].std() < 10:
        raise Uncertain("facade_support")
    return (corrected - corrected[mask].mean()) * mask, mask.astype(np.float32)


def facade_fit(roi, raster, xy, yaw):
    """Require agreement of raw edges, both scales and a unique local peak."""
    if not (
        isinstance(raster, np.ndarray)
        and raster.dtype == np.uint8
        and raster.shape == (2 * ORIGIN, 2 * ORIGIN)
        and isinstance(xy, (tuple, list, np.ndarray))
        and np.shape(xy) == (2,)
        and _finite(*xy, yaw)
        and abs(yaw) <= 360
        and max(map(abs, xy)) < 3400
    ):
        raise Uncertain("facade_seed")
    z = np.asarray(xy, dtype=float)
    corrected = facade_signal(roi)

    def signal(_):
        return corrected

    require_two_axes(roi, signal=signal)
    p = field._fit(roi, raster, z, yaw, False, signal)
    if (
        p.broad
        or p.luma < 0.87
        or p.detail < 0.80
        or math.dist(z, p.xy) > 1.35
        or abs(wrap(p.yaw - yaw)) > 1.8
    ):
        raise Uncertain("facade_weak")
    x, y = np.array(p.xy) - field.offset(p.yaw)
    seed = (0.0, p.yaw, ORIGIN + x * PXM, ORIGIN - y * PXM, 0.0)
    w, sc, j = field.refine_field(roi, raster, seed, iterations=3, signal=field.signal0)
    raw_xy = np.array([(w[2] - ORIGIN) / PXM, (ORIGIN - w[3]) / PXM]) + field.offset(w[1])
    if (
        not _finite(*w, sc, j)
        or sc < 0.67
        or sc < j - 0.04
        or math.dist(raw_xy, p.xy) > 0.42
        or abs(wrap(p.yaw - w[1])) > 0.52
    ):
        raise Uncertain("facade_disagreement")
    _verify_bands(roi, raster, np.array(p.xy), p.yaw, p, signal)
    _require_unique(raster, p, corrected, pad=17)
    return FacadePose(p.xy, p.yaw, p.luma, p.detail, p.arrow, raw_gradient=sc)


def recover_facade(roi, raster, prior, *, dt, speed, rate):
    """Independent, bounded measurement after a failed local scooter fit.

    Speed is in km/h. Only the stationary warm-up permits the longer cadence.
    A successful colour fit is corroborated by the raw radar on every frame.
    """
    if not (
        isinstance(prior, field.Pose)
        and isinstance(prior.xy, (tuple, list, np.ndarray))
        and np.shape(prior.xy) == (2,)
        and _finite(*prior.xy, prior.arrow, prior.yaw, prior.detail, prior.luma, dt, speed, rate)
        and max(abs(prior.arrow), abs(prior.yaw)) <= 180
        and prior.broad is False
        and 0.55 <= prior.luma <= 1.001
        and 0.62 <= prior.detail <= 1.001
        and 0 <= speed <= 32
        and abs(rate) <= 20
        and 0 <= dt <= (0.341 if speed == 0 and abs(rate) < 1 else 0.23)
    ):
        raise Uncertain("facade_history")
    angle = math.radians(prior.arrow + 90)
    axis = np.array([math.cos(angle), math.sin(angle)])
    xy = np.asarray(prior.xy) + axis * min(2.5, dt * speed / 3.6)
    p = facade_fit(roi, raster, xy, prior.yaw + rate * dt)
    if math.dist(p.xy, xy) > 0.51 or abs(wrap(p.arrow - prior.arrow)) > 4 + dt * 39:
        raise Uncertain("facade_motion")
    return p
