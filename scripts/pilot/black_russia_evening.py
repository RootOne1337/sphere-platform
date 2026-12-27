"""Confirm local cartography under a pink sky and grey HUD markers.

Native HUD only. A second colour mask may restore the missing half of an
intersection, but cannot select a different location or initiate a global fix.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from . import black_russia_field as field
from .black_russia_alignment import _finite, _require_unique, _verify_bands
from .black_russia_facade import facade_fit
from .black_russia_localizer import CLEAN, ORIGIN, require_two_axes
from .black_russia_radar import Uncertain, wrap


def evening_signal(roi):
    """Exclude high-value neutral overlays and their antialiased boundary."""
    if not isinstance(roi, np.ndarray) or roi.shape != (234, 234, 3) or roi.dtype != np.uint8:
        raise Uncertain("radar_shape")
    b, g, r = cv2.split(roi.astype(np.float32))
    sky = (b - g > 3) & (b - g < 37) & (r - g > -16) & (r - g < 21) & (g > 36) & (g < 147)
    keep = cv2.erode((sky & CLEAN).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    values = (b + g + r) / 3
    if keep.sum() < 18000 or values[keep].std() < 12:
        raise Uncertain("evening_support")
    return (values - values[keep].mean()) * keep, keep.astype(np.float32)


def confirm_evening(roi, raster, xy, yaw, *, acquire=False):
    """Require the ordinary winter and de-iconised fits to agree.

    Both fits must be local to the same seed. Static acquisition uses the
    ordinary bounded template search on each mask. The caller still needs
    two separate stopped frames and an independent route consistency check.
    """
    if not (
        isinstance(raster, np.ndarray)
        and raster.dtype == np.uint8
        and raster.shape == (2 * ORIGIN, 2 * ORIGIN)
        and isinstance(xy, (tuple, list, np.ndarray))
        and np.asarray(xy).shape == (2,)
        and np.isfinite([*xy, yaw]).all()
        and abs(yaw) <= 360
        and max(map(abs, xy)) < 3400
        and type(acquire) is bool
    ):
        raise Uncertain("invalid_seed")
    clean = evening_signal(roi)

    def signal(_):
        return clean

    require_two_axes(roi, signal=signal)
    check = field._fit(roi, raster, xy, yaw, acquire, signal)
    if (
        check.broad
        or not 0.89 <= check.luma <= 1.001
        or not 0.87 <= check.detail <= 1.001
        or not math.dist(xy, check.xy) <= (16.5 if acquire else 1.15)
        or not abs(wrap(check.yaw - yaw)) <= (3.0 if acquire else 1.55)
    ):
        raise Uncertain("evening_quality")
    raw = field._fit(roi, raster, xy, yaw, acquire, field.winter_signal)
    if not (
        not raw.broad
        and 0.64 <= raw.luma <= 1.001
        and 0.61 <= raw.detail <= 1.001
        and math.dist(raw.xy, check.xy) <= 0.55
        and abs(wrap(raw.yaw - check.yaw)) <= 0.60
        and abs(wrap(raw.arrow - check.arrow)) <= 0.6
    ):
        raise Uncertain("evening_disagreement")
    _verify_bands(
        roi,
        raster,
        np.asarray(check.xy if acquire else xy),
        check.yaw if acquire else yaw,
        check,
        signal,
    )
    # Cover two opposite 16.5 m acquisition offsets plus a sampling rim.
    _require_unique(raster, check, clean, pad=36)
    return check


def evening_pair(previous_roi, roi, raster, prior, *, ms, previous, speed, rate):
    """Corroborate two distinct, adjacent visual fixes against the gauge.

    A pair is only a single neutral sample. Neither pose renews the primary
    timestamp. Never hard-code a location, recorded heading or target point.
    """
    if previous_roi is None or previous_roi is roi:
        raise Uncertain("evening_history")
    v = previous.get("v")
    then = previous.get("ms")
    if not (
        previous.get("source") == "fit"
        and previous.get("road") == "watch"
        and previous.get("meter") == "ocr"
        and not previous.get("broad")
        and not previous.get("glyphs")
        and not prior.broad
        and _finite(
            v, speed, then, ms, rate, *prior.xy, prior.luma, prior.detail, prior.yaw, prior.arrow
        )
        and _finite(*(previous.get(k) for k in ("x", "y", "turn", "off", "dir", "yaw")))
        and 60 <= ms - then <= 210
        and 5 <= v <= 35
        and 5 <= speed <= 35
        and abs(v - speed) <= 5
        and abs(rate) <= 12
        and prior.luma >= 0.67
        and prior.detail >= 0.62
        and abs(previous["turn"]) <= 8
        and abs(previous["off"]) <= 1.2
        and math.dist(prior.xy, (previous["x"], previous["y"])) <= 0.005
        and abs(wrap(prior.yaw - previous["yaw"])) <= 0.02
        and abs(wrap(prior.arrow + 90 - previous["dir"])) <= 0.02
        and abs(wrap(prior.yaw - prior.arrow - 90)) <= 6
    ):
        raise Uncertain("evening_history")
    first = confirm_evening(previous_roi, raster, prior.xy, prior.yaw)
    if (
        math.dist(first.xy, prior.xy) > 0.5
        or abs(wrap(first.yaw - prior.yaw)) > 0.6
        or abs(wrap(first.arrow - prior.arrow)) > 1.0
    ):
        raise Uncertain("evening_previous")
    rad = math.radians(first.arrow + 90)
    axis = np.array([math.cos(rad), math.sin(rad)])
    seconds = (ms - then) * 0.001
    travel = seconds * (v + speed) / 7.2
    measured = confirm_evening(
        roi, raster, np.asarray(first.xy) + axis * travel, first.yaw + rate * seconds
    )
    delta = np.subtract(measured.xy, first.xy)
    along = delta @ axis
    if not (
        along >= 0.15
        and abs(along - travel) <= 0.60
        and abs(delta[0] * axis[1] - delta[1] * axis[0]) <= 0.45
        and abs(wrap(measured.yaw - first.yaw)) <= 2.5
        and abs(wrap(measured.arrow - first.arrow)) <= 4
        and abs(wrap(measured.yaw - measured.arrow - 90)) <= 6
    ):
        raise Uncertain("evening_displacement")
    return measured


def stopped_fit(roi, raster, xy, yaw):
    """Check a stationary seed. The caller still has to verify a second frame."""
    original = None
    try:
        original = field.register(roi, raster, xy, yaw, acquire=True)
        if original.luma >= 0.67 and original.detail >= 0.62 and not original.broad:
            return original
    except Uncertain as exc:
        if str(exc) not in {
            "weak_registration",
            "weak_acquisition",
            "too_little_map",
            "little_detail",
        }:
            raise
    try:
        alternate = confirm_evening(roi, raster, xy, yaw, acquire=True)
    except Uncertain as exc:
        if str(exc) not in {
            "weak_registration",
            "weak_acquisition",
            "low_align",
            "evening_support",
        }:
            raise
        try:
            alternate = facade_fit(roi, raster, xy, yaw)
        except Uncertain:
            alternate = None
        if alternate is None:
            raise
    if original is not None and (
        math.dist(original.xy, alternate.xy) > 0.55 or abs(wrap(original.yaw - alternate.yaw)) > 0.6
    ):
        raise Uncertain("evening_disagreement")
    return alternate
