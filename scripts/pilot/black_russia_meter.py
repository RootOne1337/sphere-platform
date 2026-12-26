"""Passive reading and timing estimates for the 1920 x 1080 mining meter.

The caller supplies a trusted local reference and monotonic times in seconds.
No capture, waiting, input, task progression or inference of payment.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

_MARKERS = ((1465, 606, 1626, 814), (1796, 38, 1844, 94))
_LEFT, _RIGHT = 235, 1704
_MIN_SCORE = 0.936
_LEAD = 0.156


def _frame(image):
    return (
        isinstance(image, np.ndarray) and image.shape == (1080, 1920, 3) and image.dtype == np.uint8
    )


def _patches(image):
    return tuple(cv2.cvtColor(image[y:v, x:u], cv2.COLOR_BGR2GRAY) for x, y, u, v in _MARKERS)


@dataclass(frozen=True, eq=False)
class MeterReference:
    """Keep only the fixed fingerprint and close icons from a local BGR frame."""

    fingerprint: np.ndarray
    close: np.ndarray

    @classmethod
    def from_frame(cls, image):
        if not _frame(image):
            raise ValueError("meter_reference")
        return cls(*_patches(image))

    def __post_init__(self):
        for name, (x, y, u, v) in zip(("fingerprint", "close"), _MARKERS, strict=True):
            patch = getattr(self, name)
            if (
                not isinstance(patch, np.ndarray)
                or patch.dtype != np.uint8
                or patch.shape != (v - y, u - x)
                or patch.std() < 5
            ):
                raise ValueError("meter_reference")
            fixed = patch.copy()
            fixed.flags.writeable = False
            object.__setattr__(self, name, fixed)


@dataclass(frozen=True)
class Reading:
    t: float
    x: float
    left: int
    right: int
    score: float

    @property
    def zone(self):
        """Inclusive horizontal edges in original screen pixels."""
        return self.left, self.right


@dataclass(frozen=True)
class Plan:
    send_at: float
    hit_at: float
    speed: float
    target: float
    sample: Reading


def _number(value):
    return (type(value) is float and math.isfinite(value)) or (
        type(value) is int and abs(value) <= 2**53
    )


def _valid(q):
    return (
        isinstance(q, Reading)
        and _number(q.t)
        and q.t >= 0
        and _number(q.score)
        and _MIN_SCORE < q.score <= 1
        and _number(q.x)
        and _LEFT <= q.x < _RIGHT
        and type(q.left) is int
        and type(q.right) is int
        and _LEFT <= q.left <= q.right < _RIGHT
        and 89 <= q.right - q.left + 1 <= 601
    )


def read_meter(frame, ref, *, t):
    """Return one unambiguous reading, or None for a missing or obscured meter."""
    if not _frame(frame) or not isinstance(ref, MeterReference) or not _number(t) or t < 0:
        return None
    score = min(
        float(cv2.matchTemplate(p, template, cv2.TM_CCOEFF_NORMED)[0, 0])
        for p, template in zip(_patches(frame), (ref.fingerprint, ref.close), strict=True)
    )
    if not _MIN_SCORE < score <= 1:
        return None
    band = frame[326:395, _LEFT:_RIGHT]
    red = cv2.inRange(band, (0, 0, 140), (95, 104, 255))
    green = cv2.inRange(band, (0, 85, 0), (72, 255, 67))
    r = np.flatnonzero(np.count_nonzero(red, axis=0) >= 24) + _LEFT
    g = np.flatnonzero(np.count_nonzero(green, axis=0) >= 16) + _LEFT
    if not 9 <= len(r) <= 21 or r[-1] - r[0] + 1 != len(r) or len(g) < 3:
        return None
    left, right = int(g[0]), int(g[-1])
    gaps = np.flatnonzero(np.diff(g) > 1)
    # JPEG can leave one or two isolated chroma columns one pixel beyond
    # the edge. Trim that fringe without filling an interior break.
    if len(gaps) and gaps[0] < 2 and g[gaps[0] + 1] - g[gaps[0]] == 2:
        left, gaps = int(g[gaps[0] + 1]), gaps[1:]
    if len(gaps) and gaps[-1] >= len(g) - 3 and g[gaps[-1] + 1] - g[gaps[-1]] == 2:
        right, gaps = int(g[gaps[-1]]), gaps[:-1]
    if len(gaps) == 1:
        # A pointer can obscure the middle of one zone. Both ends of the
        # missing run must match the pointer, allowing chroma subsampling.
        i = gaps[0]
        a, b = g[i] + 1, g[i + 1] - 1
        if (
            b - a + 1 > 24
            or abs(a - r[0]) > 2
            or abs(b - r[-1]) > 2
            or r[0] - left <= 3
            or right - r[-1] <= 3
        ):
            return None
    elif len(gaps) or not (r[-1] < left - 3 or r[0] > right + 3):
        # A pointer touching an outer edge can hide the actual boundary.
        return None
    q = Reading(t, float(r[0] + r[-1]) / 2, left, right, score)
    return q if _valid(q) else None


def plan_meter(first, second, *, now):
    """Estimate a single direct crossing. Never extrapolate around a bounce."""
    if not (_valid(first) and _valid(second) and _number(now)):
        return None
    dt = second.t - first.t
    if (
        first.zone != second.zone
        or not first.t + 0.2 <= second.t <= first.t + 1.04
        or not second.t <= now <= second.t + 1.04
        or dt <= 0
    ):
        return None
    measured = (second.x - first.x) / dt
    if not 402 <= abs(measured) <= 534:
        return None
    speed = math.copysign(0.41 * abs(measured) + 0.59 * 486, measured)
    target = (second.left + second.right) / 2
    hit_at = second.t + (target - second.x) / speed
    send_at = hit_at - _LEAD
    if not now + 0.104 <= send_at <= now + 0.936:
        return None
    return Plan(send_at, hit_at, speed, target, second)


def meter_outcome(before, after, *, plan=None):
    """Describe later visual evidence only. A vanished meter proves no outcome."""
    if not (_valid(before) and _valid(after)) or after.t <= before.t:
        return "unconfirmed"
    if plan is not None and (
        not isinstance(plan, Plan)
        or plan.sample != before
        or not _number(plan.hit_at)
        or not before.t < plan.hit_at < after.t
    ):
        return "unconfirmed"
    if before.zone == after.zone:
        return "unchanged"
    if abs(before.left - after.left) > 2 and abs(before.right - after.right) > 2:
        return "zone_changed"
    return "unconfirmed"
