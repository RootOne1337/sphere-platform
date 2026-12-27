"""Audit one mine walking leg from two settled HUD pairs and an independent endpoint.

Range change is radial, never a travelled distance or a position update.
This module does not capture frames, issue input or confirm a job interaction.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real
from typing import Literal

import numpy as np

from .black_russia_mine_fix import XY, Fix
from .black_russia_mine_floor import MineFloor, Step
from .black_russia_mine_heading import edge_metres, marker_offset
from .black_russia_mine_target import Target, check_pair
from .black_russia_radar import Uncertain, wrap


@dataclass(frozen=True)
class View:
    """Two fresh observations at one standstill. Replace track on every reassignment."""

    first: Target | None
    second: Target | None
    track: str
    first_s: float
    second_s: float


@dataclass(frozen=True)
class Progress:
    """Bounds on horizontal approach to the same fixed marker, in metres."""

    before_m: int
    after_m: int
    lower_m: float
    upper_m: float
    before_clipped: bool
    after_clipped: bool
    before_offset_deg: float | None
    offset_deg: float | None

    @property
    def closer(self) -> bool:
        return self.lower_m > 0


@dataclass(frozen=True)
class Assessment:
    """'blocked' vetoes a proposed continuation. It does not identify a collision."""

    status: Literal["measured", "needs_fix", "blocked"]
    reason: str
    progress: Progress | None = None
    expected_gain_m: float | None = None
    along_m: float | None = None
    cross_track_m: float | None = None
    miss_m: float | None = None

    @property
    def complete(self) -> bool:
        return self.status == "measured"


def _number(value, low, high):
    return isinstance(value, Real) and not isinstance(value, bool) and low <= value <= high


def _reading(view: View):
    if not (
        isinstance(view, View)
        and isinstance(view.track, str)
        and 0 < len(view.track.strip()) <= 96
        and _number(view.first_s, 0, 1e12)
        and _number(view.second_s, 0, 1e12)
        and 0.08 <= view.second_s - view.first_s <= 1.5
    ):
        return None
    for target in (view.first, view.second):
        if not (
            isinstance(target, Target)
            and type(target.x) is int
            and type(target.y) is int
            and type(target.clipped) is bool
            and type(target.evidence) is str
            and type(target.kind) is str
            and type(target.metres) is int
            and _number(target.score, 0, 1)
            and _number(target.digit_score, 0, 1)
        ):
            return None
    first, second = view.first, view.second
    if first.clipped or second.clipped:
        metres = edge_metres(first, second)
        return None if metres is None else (metres, None)
    if check_pair(first, second) is None:
        return None
    # Near an edge a pin can be intact but outside the camera calibration.
    a, b = marker_offset(first), marker_offset(second)
    return second.metres, None if a is None or b is None else (a + b) / 2


def _range(metres, vertical):
    # Same envelope as mine_fix, extended to short ranges. Allow either
    # horizontal or slant display and one metre of integer uncertainty per end.
    return math.sqrt(max(0.0, (metres - 1) ** 2 - vertical**2)), metres + 1


def compare_views(before: View, after: View, *, max_vertical_m: float = 2.5) -> Progress | None:
    """Check all four readings. Never reuse a carried range from a camera turn."""
    if not _number(max_vertical_m, 0, 5):
        return None
    a, b = _reading(before), _reading(after)
    if (
        a is None
        or b is None
        or before.track != after.track
        or before.second.kind != after.second.kind
        or not 0 < after.first_s - before.second_s <= 8
        or len({id(t) for t in (before.first, before.second, after.first, after.second)}) != 4
    ):
        return None
    low0, high0 = _range(a[0], max_vertical_m)
    low1, high1 = _range(b[0], max_vertical_m)
    return Progress(
        a[0],
        b[0],
        low0 - high1,
        high0 - low1,
        before.second.clipped,
        after.second.clipped,
        a[1],
        b[1],
    )


def _point(value, extra):
    """Keep the supplied uncertainty of a Fix even when adding another bound."""
    if not _number(extra, 0, 6):
        return None
    if isinstance(value, Fix):
        if not _number(value.radius_m, 0, 6):
            return None
        extra += value.radius_m
        value = value.xy
    if not isinstance(value, (tuple, list, np.ndarray)):
        return None
    if isinstance(value, np.ndarray) and value.ndim != 1:
        return None
    if len(value) != 2:
        return None
    x, y = value
    if not all(_number(n, -10000, 10000) for n in (x, y)):
        return None
    return (float(x), float(y)), float(extra)


def _compatible(point, goal, error, reported, vertical):
    low, high = _range(reported, vertical)
    return low - error <= math.dist(point, goal) <= high + error


def assess_leg(
    floor: MineFloor,
    start_xy: XY | Fix,
    step: Step,
    goal_xy: XY | Fix,
    before: View,
    after: View,
    *,
    finish_xy: XY | Fix | None = None,
    start_error_m: float = 0.0,
    finish_error_m: float | None = None,
    goal_error_m: float = 1.0,
    max_vertical_m: float = 2.5,
) -> Assessment:
    """Check one proposed chord against measured endpoints and the HUD.

    Supply a floor-validated measurement or independent Fix for finish_xy,
    never the estimate from a gesture, duration or assumed speed. A raw XY
    needs an explicit error radius. Uncertainties are bounds, added linearly.
    The caller verifies continuity, a stationary target and one leg only.
    """
    progress = compare_views(before, after, max_vertical_m=max_vertical_m)
    if progress is None:
        return Assessment("blocked", "unconfirmed_readings")

    origin = _point(start_xy, start_error_m)
    landmark = _point(goal_xy, goal_error_m)
    waypoint = _point(step.point, 0) if isinstance(step, Step) else None
    if not isinstance(floor, MineFloor) or not origin or not landmark or not waypoint:
        return Assessment("blocked", "invalid_geometry", progress)
    start, e0 = origin
    goal, eg = landmark
    end = waypoint[0]
    length = math.dist(start, end)
    if not (
        0.8 <= length <= 7
        and _number(step.length, 0.8, 7)
        and abs(length - step.length) <= 0.01
        and _number(step.bearing, -180, 180)
        and abs(wrap(math.degrees(math.atan2(end[1] - start[1], end[0] - start[0])) - step.bearing))
        <= 0.1
    ):
        return Assessment("blocked", "invalid_step", progress)
    expected = math.dist(start, goal) - math.dist(end, goal)
    tolerance = min(floor.cell, 0.20 * length)

    along = side = miss = None

    def report(status, reason):
        return Assessment(status, reason, progress, expected, along, side, miss)

    measured = None
    if finish_xy is not None:
        error = 0 if isinstance(finish_xy, Fix) and finish_error_m is None else finish_error_m
        measured = _point(finish_xy, error)
        if measured is None:
            return report("blocked", "invalid_measurement")
        finish, e1 = measured
        ux, uy = (end[0] - start[0]) / length, (end[1] - start[1]) / length
        dx, dy = finish[0] - start[0], finish[1] - start[1]
        along, side, miss = dx * ux + dy * uy, abs(dx * uy - dy * ux), math.dist(finish, end)
    elif finish_error_m is not None:
        return report("blocked", "missing_measurement")

    if not _compatible(start, goal, e0 + eg, progress.before_m, max_vertical_m):
        return report("blocked", "start_range_conflict")
    try:
        _, retreat = floor.chord(start, end)
    except Uncertain as exc:
        return report("blocked", f"plan_{exc}")
    if retreat and length > 2.65:
        return report("blocked", "long_retreat")
    if length > 6.2:
        return report("blocked", "long_stride")
    # The change of distance to any fixed landmark cannot exceed the
    # displacement, irrespective of how uncertain the landmark is.
    max_displacement = length + e0 + tolerance
    if progress.lower_m > max_displacement or progress.upper_m < -max_displacement:
        return report("blocked", "range_jump")
    if not _compatible(end, goal, tolerance + eg, progress.after_m, max_vertical_m):
        return report("blocked", "range_excludes_waypoint")
    if measured is None:
        if not progress.closer:
            return report("needs_fix", "no_confirmed_closing")
        if progress.offset_deg is None:
            return report("needs_fix", "range_only")
        return report("needs_fix", "radial_progress_only")

    # A range-compatible endpoint may still lie anywhere on a circular arc.
    # Require the measured vector to finish within one cell of this waypoint.
    if not _compatible(finish, goal, e1 + eg, progress.after_m, max_vertical_m):
        return report("blocked", "finish_range_conflict")
    if miss > tolerance + e0 + e1:
        return report("blocked", "missed_waypoint")
    if miss + e0 + e1 > tolerance:
        return report("needs_fix", "position_uncertain")
    try:
        _, retreat = floor.chord(start, finish)
    except Uncertain as exc:
        return report("blocked", f"observed_{exc}")
    if retreat and math.dist(start, finish) > 2.65:
        return report("blocked", "observed_long_retreat")
    return report("measured", "endpoint_confirmed")
