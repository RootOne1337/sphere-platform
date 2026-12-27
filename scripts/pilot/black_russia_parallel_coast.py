"""Stationary, parallel run-out on a reviewed straight. No motion or retries."""

from __future__ import annotations

import math
from collections.abc import Callable
from numbers import Real

import numpy as np

from .black_russia_course import Course
from .black_russia_radar import Uncertain, wrap
from .black_russia_rejoin import (
    AtRest,
    Rejoin,
    _residual_highway,
    _stationary,
    coast_distance,
    rejoin,
)
from .black_russia_walk import aim

Points = tuple[tuple[float, float], ...]


def _finite(*values):
    return all(isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v) for v in values)


def _rest(first, second, stopped_ms, now_ms):
    for p in (first, second):
        if (
            not isinstance(p, AtRest)
            or not isinstance(p.xy, (tuple, list, np.ndarray))
            or (isinstance(p.xy, np.ndarray) and p.xy.shape != (2,))
            or len(p.xy) != 2
            or not _finite(*p.xy, p.score, p.detail, p.heading, p.yaw)
        ):
            raise Uncertain("unverified_rest")
    # These are capture timestamps in the caller's monotonic clock. The
    # previous vehicle trace can use a different clock (device uptime).
    if (
        any(type(t) is not int for t in (stopped_ms, first.ms, second.ms, now_ms))
        or not 0 <= stopped_ms < first.ms < second.ms <= now_ms
        or now_ms - first.ms > 2100
        or now_ms - second.ms > 500
    ):
        raise Uncertain("stale_rest")
    _stationary(first, second)


def _straight(course, start, end):
    a = course.at(start)
    axis = course.at(end) - a
    length = float(np.linalg.norm(axis))
    if length < 0.99 * (end - start):
        raise Uncertain("curved_carry")
    axis /= length
    right = axis[::-1] * [1, -1]
    # Check every original segment, even a short corner between probes.
    mask = (course.s[1:] > start) & (course.s[:-1] < end)
    vertices = course.points[(course.s > start) & (course.s < end)]
    if np.any(
        course.delta[mask] @ axis < math.cos(math.radians(3)) * course.lengths[mask]
    ) or np.any(abs((vertices - a) @ right) > 0.25):
        raise Uncertain("curved_carry")
    return axis, right


def _station(course, p, start):
    pr = course.project(p.xy, start, 24.5)
    # A nearby crossing or return leg makes the stopped position ambiguous,
    # even when the ordinary forward search excludes that distant station.
    t = np.clip(((p.xy - course.start) * course.delta).sum(1) / course.lengths**2, 0, 1)
    gap = np.linalg.norm(course.start + t[:, None] * course.delta - p.xy, axis=1)
    station = course.s[:-1] + t * course.lengths
    if np.any((gap <= pr.lateral + 1.5) & (abs(station - pr.along) > 15)):
        raise Uncertain("parallel_ambiguous")
    return pr


def _movement(course, last, first, second, history):
    if (
        not isinstance(last, dict)
        or not _finite(*(last.get(k) for k in ("x", "y", "s", "dir", "turn", "score", "fine")))
        or last.get("source") != "fit"
        or last.get("meter") != "ocr"
        or type(last.get("v")) is not int
        or not 0.68 <= last["score"] <= 1.001
        or not 0.60 <= last["fine"] <= 1.001
    ):
        raise Uncertain("ambiguous_previous")
    distance = coast_distance(last["v"], history)
    # Use the original release, speed, search-window and carry gates. The only
    # candidate for reconsideration is a displaced long run-out.
    try:
        rejoin(course, last, first, second, coast_history=history)
    except Uncertain as exc:
        if str(exc) != "displaced":
            raise
    else:
        raise Uncertain("not_parallel_coast")
    start = last["s"]
    previous = np.array([last["x"], last["y"]])
    pr = _station(course, second, start)
    if not 1.25 < pr.lateral <= 1.80 or course.length - pr.along < 22:
        raise Uncertain("outside_parallel")
    axis, right = _straight(course, start, pr.along + 22)
    offset = previous - course.at(start)
    side = float(offset @ right)
    if (
        abs(last["turn"]) > 12
        or abs(offset @ axis) > 0.20
        or abs(aim((0, 0), axis, last["dir"])) > 5
    ):
        raise Uncertain("parallel_push")
    for p, fix in ((first, _station(course, first, start)), (second, pr)):
        delta = fix.along - start
        drift = math.dist(p.xy, previous)
        residual = p.xy - course.at(fix.along)
        signed = float(residual @ right)
        angle = aim(previous, p.xy, last["dir"])
        if (
            delta <= 6.4
            or abs(delta - drift) > 0.35
            or abs(angle) > 3
            or abs(drift * math.sin(math.radians(angle))) > 0.40
            or abs(wrap(p.heading - last["dir"])) > 4.5
            or abs(wrap(p.heading - math.degrees(math.atan2(axis[1], axis[0])))) > 5
            or fix.lateral > 1.80
            or side * signed <= 0
            or abs(signed - side) > 0.45
            or abs(residual @ axis) > 0.20
        ):
            raise Uncertain("parallel_push")
        # Require the release measurements to support both poses, also
        # inside the ordinary speed-derived range.
        if (
            not distance - 1.25
            <= drift
            <= min(24.0, distance + min(3.5, 0.40 * last["v"] / 3.6 + 0.35))
        ):
            raise Uncertain("outside_carry")
    return pr, math.dist(previous, second.xy)


def _merge(course, p, along):
    end = along + 16
    i = int(np.searchsorted(course.s, end, side="right"))
    if course.s[i] - end < 0.20:
        end = float(course.s[i])
        i += 1
    goal = course.at(end)
    tangent = course.delta[i - 1] / course.lengths[i - 1]
    angle = math.radians(p.heading)
    start = np.asarray(p.xy, dtype=float)
    arm = (end - along) / 3
    a = start + arm * np.array([math.cos(angle), math.sin(angle)])
    b = goal - arm * tangent
    # Convex derivative hull bounds speed from below and acceleration from
    # above over the whole cubic, not only its sampled vertices.
    d = 3 * np.diff([start, a, b, goal], axis=0)
    lower = float((d @ ((goal - start) / math.dist(goal, start))).min())
    upper = float(np.linalg.norm(2 * np.diff(d, axis=0), axis=1).max())
    if lower <= 0 or upper / lower**2 > 1 / 12:
        raise Uncertain("parallel_curvature")
    t = np.linspace(0, 1, 21)[:, None]
    curve = (1 - t) ** 3 * start + 3 * t * (1 - t) ** 2 * a + 3 * t**2 * (1 - t) * b + t**3 * goal
    resumed = Course(np.vstack((curve, course.points[i:])), vehicle=True)
    if abs(aim(start, resumed.at(4), p.heading)) > 12:
        raise Uncertain("rejoin_angle")
    # Include the next original vertex after the initial suffix buffer.
    tail = int(np.searchsorted(course.s, min(end + 6, course.length)))
    checked = len(curve) + tail - i + 1
    return resumed, end, checked


def parallel_coast(
    course: Course,
    last: dict,
    first: AtRest,
    second: AtRest,
    *,
    coast_history,
    stopped_ms: int,
    now_ms: int,
    verify: Callable[[Points], bool],
    highway=(),
) -> Rejoin:
    """Review only the displaced case, after release and two new rest fixes.

    stopped_ms is a capture barrier after independently confirmed release.
    verify receives immutable world XY vertices from the second fix through
    the merge and an original suffix buffer. It must positively certify the
    swept road, level, lane, clearance and obstacles for this exact geometry.
    Returning a Rejoin is not permission to move. Repeat the foreground,
    traffic and launch guards and rebuild the speed envelope separately.
    """
    _rest(first, second, stopped_ms, now_ms)
    pr, drift = _movement(course, last, first, second, coast_history)
    route, merge, checked = _merge(course, second, pr.along)
    points = tuple(tuple(map(float, xy)) for xy in route.points)
    spans = _residual_highway(highway, course, merge, route.length)
    if not callable(verify) or verify(points[:checked]) is not True:
        raise Uncertain("parallel_unverified")
    return Rejoin(points, spans, pr.along, pr.lateral, drift)
