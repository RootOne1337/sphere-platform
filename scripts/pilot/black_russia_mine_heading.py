"""Passive camera-relative heading in a checked native mine scene.

An arrow alone cannot supply north. A turn carries the last verified range
only while the caller independently confirms no movement and the same task.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .black_russia_mine_target import Target, check_pair
from .black_russia_radar import Uncertain, mini_angle, tile, wrap


@dataclass(frozen=True)
class Arrow:
    """Avatar direction in the HUD plane, counterclockwise from screen right."""

    degrees: float
    coarse: float | None
    shape: float
    recovered: bool


@dataclass(frozen=True)
class TurnEstimate:
    """Estimated relative angle after an in-place turn. No fresh range reading."""

    kind: str
    offset_deg: float
    carried_metres: int


def _moment(weights):
    y, x = np.nonzero(weights)
    w = weights[y, x].astype(float)
    z = x - 1j * y
    centre = np.average(z, weights=w)
    z -= centre
    moment = np.average(z**3, weights=w)
    phase = math.degrees(math.atan2(moment.imag, moment.real)) / 3
    return phase, float(abs(moment) / np.average(abs(z) ** 3, weights=w)), centre


def _interval(value, limit):
    return type(value) in (float, int) and math.isfinite(value) and 0 < value <= limit


def read_arrow(
    frame: np.ndarray, *, previous: Arrow | None = None, elapsed_s: float | None = None
) -> Arrow | None:
    """Measure the current arrow. A preceding direct observation may resolve one gap."""
    if (
        not isinstance(frame, np.ndarray)
        or frame.shape != (1080, 1920, 3)
        or frame.dtype != np.uint8
    ):
        return None
    radar = tile(frame)
    patch = radar[95:137, 95:137]
    h, s, v = cv2.split(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV))
    mask = np.uint8((h > 14) & (h < 34) & (s > 100) & (v > 156))
    count, labels, stats, centres = cv2.connectedComponentsWithStats(mask)
    if count < 2:
        return None
    i = int(np.argmax(stats[1:, 4])) + 1
    x, y, w, height, area = stats[i]
    if (
        not 215 <= area <= 326
        or mask.sum() - area > 8
        or min(x, y) < 2
        or max(x + w, y + height) > 40
        or min(w, height) < 19
        or max(w, height) > 30
    ):
        return None
    component = np.uint8(labels == i)
    spread = cv2.dilate(component, np.ones((3, 3), np.uint8))
    # Weight partly transparent edges as well as solid pixels. The angle of
    # the third central moment has three branches separated by 120 degrees.
    rb = patch[:, :, 2].astype(float) - patch[:, :, 0]
    weights = np.clip((rb - 7) / 222, 0, 1) * spread
    if not 125 <= weights.sum() <= 205:
        return None
    phase, shape, centre = _moment(weights)
    binary, _, _ = _moment(component)
    axis = math.degrees(math.atan2(centres[i, 1] - 20.7, 20.7 - centres[i, 0]))
    angle = wrap(phase + 120 * round((axis - phase) / 120))
    shift = (20.7 - 20.7j - centre) * np.exp(-1j * math.radians(angle))
    if (
        not 0.58 <= shape <= 0.76
        or not 2.5 <= shift.real <= 4.75
        or abs(shift.imag) > 1.5
        or abs((binary - phase + 60) % 120 - 60) > 2.2
    ):
        return None
    try:
        coarse = mini_angle(radar)
    except Uncertain:
        if (
            previous is None
            or previous.recovered
            or not _interval(elapsed_s, 0.25)
            or area < 235
            or shape < 0.615
            or abs(shift.imag) > 1.25
            or not abs(wrap(angle - previous.degrees)) <= 5
        ):
            return None
        field = cv2.cvtColor(radar[73:161, 73:161], cv2.COLOR_BGR2HSV)
        candidates = cv2.inRange(field, (15, 101, 157), (33, 255, 255))
        sizes = cv2.connectedComponentsWithStats(candidates)[2][1:, 4]
        if np.count_nonzero(sizes >= 110) != 1:
            return None
        return Arrow(angle, None, shape, True)
    if abs(wrap(angle - coarse)) > 8:
        return None
    return Arrow(angle, coarse, shape, False)


def camera_yaw(raw_heading: float, arrow: Arrow | None) -> float | None:
    """Convert raw game heading from the same observation to XY camera yaw."""
    if (
        type(raw_heading) not in (int, float)
        or not 0 <= raw_heading <= 360
        or arrow is None
        or not math.isfinite(arrow.degrees)
    ):
        return None
    return wrap(raw_heading + 180 - arrow.degrees)


def marker_offset(target: Target | None) -> float | None:
    """Camera-relative left-positive offset for a confirmed, non-edge distant pin."""
    if (
        target is None
        or target.kind not in ("ore", "belt")
        or target.evidence not in ("pin", "compressed_pin")
        or target.clipped
        or not 220 <= target.x <= 1700
        or not 350 <= target.y <= 560
        or type(target.metres) is not int
        or not 14 <= target.metres <= 28
        or not 0.9 <= target.score <= 1
        or not 0.94 <= target.digit_score <= 1
    ):
        return None
    # Effective focal length in native pixels and camera setback in metres.
    beta = math.atan2(960 - target.x, 1015.24)
    return math.degrees(beta + math.asin(2.525 * math.sin(beta) / target.metres))


def turn_estimate(
    first: Target | None,
    second: Target | None,
    before: Arrow | None,
    after: Arrow | None,
    *,
    expected: str,
    stationary: bool,
    elapsed_s: float,
) -> TurnEstimate | None:
    """Carry one validated ray during a camera-only turn, never through a walk.

    The caller confirms task continuity and stationarity through the interval.
    An absent HUD, prior movement or changed job phase invalidates this history.
    """
    if (
        stationary is not True
        or not _interval(elapsed_s, 8.0)
        or before is None
        or after is None
        or before.recovered
        or not math.isfinite(before.degrees)
        or not math.isfinite(after.degrees)
    ):
        return None
    target = check_pair(first, second)
    delta = marker_offset(target)
    if target is None or delta is None or target.kind != expected:
        return None
    return TurnEstimate(target.kind, wrap(delta + after.degrees - before.degrees), target.metres)


def edge_metres(first: Target | None, second: Target | None) -> int | None:
    """Read only repeated range at a known clamp. Never infer an offscreen angle."""
    if first is None or second is None or first is second:
        return None
    if (
        first.kind not in ("belt", "ore")
        or first.kind != second.kind
        or first.metres != second.metres
    ):
        return None
    for target in (first, second):
        if (
            not target.clipped
            or target.evidence not in ("pin", "compressed_pin")
            or type(target.metres) is not int
            or not 1 <= target.metres <= 99
            or not 0.9 <= target.score <= 1
            or not 0.94 <= target.digit_score <= 1
            or not 63 <= target.x <= 1857
            or not 110 <= target.y <= 983
            or min(abs(target.x - 67), abs(target.x - 1853), abs(target.y - 979)) > 3
        ):
            return None
    return second.metres if math.hypot(first.x - second.x, first.y - second.y) <= 6 else None
