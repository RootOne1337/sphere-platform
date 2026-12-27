"""Passive diagnostic of the 1920 x 1080 scooter road probe's field of view.

Only negative evidence. Even the absence of a geometric limit says nothing
about a clear road, the current game state or the detector's ability to see
a person. Ground projections assume the original camera and a locally flat
road. The caller must describe occlusions and verify the current pose.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real
from typing import Literal

import numpy as np

# Effective focal length, horizon row, depth scale (px m), camera setback (m).
# Local sensitivity cases from archived observations, not error bounds. The
# first excludes the passenger vehicles assessed in the two stop reviews.
_MODELS = (
    (1147.6645, 309.3946, 2736.8183, 6.8530),
    (1176.7623, 297.7453, 3126.5379, 7.4265),
    (1150.8518, 295.4326, 3207.5391, 7.0343),
    (1060.8252, 318.4664, 2552.5692, 5.2146),
)
_CROP = (416, 272, 1504, 912)
_STEP = 0.1


@dataclass(frozen=True)
class FramePose:
    """World metres and camera yaw in degrees. The vehicle heading is separate.

    Set trusted only for a fresh verified view, local fit and compatible
    camera on level ground. Uncertainty parameters may widen the stress test.
    """

    xy: tuple[float, float]
    yaw: float
    trusted: bool
    position_error_m: float = 0.10
    yaw_error_deg: float = 1.0


@dataclass(frozen=True)
class FrameCoverage:
    """Distances start at the supplied polyline's first vertex.

    first_limit_m is the start of the first potentially obscured subsegment.
    min_margin_px includes both crop and mask edges over the entire input.
    center_exit_m is a separate nominal centreline-only crop diagnostic.
    """

    reason: Literal["unknown", "crop_limit", "mask_limit", "no_limit_found"] = "unknown"
    first_limit_m: float | None = None
    min_margin_px: float | None = None
    center_exit_m: float | None = None


def _number(value):
    return (
        isinstance(value, Real)
        and not isinstance(value, bool)
        and -1e6 <= value <= 1e6
        and math.isfinite(value)
    )


def _sequence(value):
    return isinstance(value, (tuple, list)) or isinstance(value, np.ndarray) and value.ndim >= 1


def _vector(value, size):
    return _sequence(value) and len(value) == size and all(_number(v) for v in value)


def _screen_bounds(model, d, side, radius):
    """Enclose the image of the entire ground disk, including the near side."""
    f, horizon, scale, setback = model
    z = d + setback
    if z <= radius:
        return None
    # Tangents to the circle in the (depth, right) plane give both extrema
    # of right / depth. Projecting just the two side points would be unsound.
    denom = (z - radius) * (z + radius)
    width = radius * math.sqrt(denom + side * side)
    return (
        960 + f * (side * z - width) / denom - 6,
        horizon + scale / (z + radius) - 3,
        960 + f * (side * z + width) / denom + 6,
        horizon + scale / (z - radius) + 3,
    )


def _nominal_exit(a, b):
    """First nominal centreline contact with the crop along one linear segment."""
    f, horizon, scale, setback = _MODELS[0]

    def slacks(d, side):
        z = d + setback
        left, top, right, bottom = _CROP
        return (
            f * side + (960 - left) * z,
            (right - 960) * z - f * side,
            (horizon - top) * z + scale,
            (bottom - horizon) * z - scale,
        )

    # The denominator is positive here. The four inequalities become
    # affine in the segment parameter, so a first exit needs no sampling.
    exit_at = None
    for start, end in zip(slacks(*a), slacks(*b), strict=True):
        if start <= 0:
            return 0.0
        if end <= 0:
            t = start / (start - end)
            exit_at = t if exit_at is None else min(t, exit_at)
    return exit_at


def frame_coverage(polyline, pose: FramePose, *, band_m: float, occlusions) -> FrameCoverage:
    """Flag possible blind spots on an ordered world polyline of at most 16 m.

    band_m is a positive half-width, in metres. Occlusions are native pixel
    rectangles (left, top, right, bottom). Passing () explicitly tests only
    the road crop. Include known HUD masks and the rider for a visible-area
    check. No result authorizes motion or releases an obstacle.
    """
    unknown = FrameCoverage()
    if not (
        isinstance(pose, FramePose)
        and pose.trusted is True
        and _vector(pose.xy, 2)
        and _number(pose.yaw)
        and abs(pose.yaw) <= 180
        and _number(pose.position_error_m)
        and 0.1 <= pose.position_error_m <= 3
        and _number(pose.yaw_error_deg)
        and 1 <= pose.yaw_error_deg <= 20
        and _number(band_m)
        and 0 < band_m <= 3
        and _sequence(polyline)
        and 2 <= len(polyline) <= 192
        and _sequence(occlusions)
        and len(occlusions) <= 32
    ):
        return unknown
    masks = []
    for rect in occlusions:
        if not _vector(rect, 4):
            return unknown
        x, y, u, v = map(float, rect)
        if not (0 <= x < u <= 1920 and 0 <= y < v <= 1080):
            return unknown
        masks.append((x, y, u, v))
    x0, y0 = map(float, pose.xy)
    angle = math.radians(pose.yaw)
    c, s = math.cos(angle), math.sin(angle)
    points = []
    for point in polyline:
        if not _vector(point, 2):
            return unknown
        x, y = float(point[0]) - x0, float(point[1]) - y0
        d, side = x * c + y * s, x * s - y * c
        if math.hypot(d, side) > 16.001 or d < -1:
            return unknown
        points.append((d, side))

    scale = 2 * math.sin(math.radians(pose.yaw_error_deg) / 2)
    base = float(band_m) + float(pose.position_error_m)
    first = center_exit = None
    reason = "no_limit_found"
    minimum = math.inf
    travelled = 0.0
    left, top, right, bottom = _CROP
    for a, b in zip(points, points[1:]):
        length = math.dist(a, b)
        if length < 1e-6 or travelled + length > 16.000001:
            return unknown
        if center_exit is None:
            cut = _nominal_exit(a, b)
            if cut is not None:
                center_exit = travelled + cut * length
        count = math.ceil(length / _STEP)
        for i in range(count):
            t = (i + 0.5) / count
            d = a[0] + t * (b[0] - a[0])
            side = a[1] + t * (b[1] - a[1])
            # Rotation moves the midpoint by at most this chord length.
            # Adding half the span covers the complete interval under any
            # rotation, including the caps and the joins between segments.
            radius = base + scale * math.hypot(d, side) + length / (2 * count)
            for model in _MODELS:
                bounds = _screen_bounds(model, d, side, radius)
                if bounds is None:
                    return unknown
                x, y, u, v = bounds
                crop = min(x - left, y - top, right - u, bottom - v)
                gap = math.inf
                for lft, up, rgt, down in masks:
                    gap = min(gap, max(lft - u, x - rgt, up - v, y - down))
                minimum = min(minimum, crop, gap)
                if first is None and min(crop, gap) <= 0:
                    first = travelled + i * length / count
                    reason = "crop_limit" if crop <= 0 else "mask_limit"
        travelled += length
    return FrameCoverage(reason, first, minimum, center_exit)
