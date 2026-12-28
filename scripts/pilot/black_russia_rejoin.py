"""Evaluate a stationary rejoin on the remaining inspected route, without driving.

The caller supplies consecutive observations from the live foreground session.
No guessed speed, rotated view, unconfirmed release or infinite retry is accepted.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .black_russia_course import Course
from .black_russia_radar import Uncertain, wrap
from .black_russia_walk import aim


@dataclass(frozen=True)
class AtRest:
    ms: int
    xy: tuple[float, float]
    heading: float
    yaw: float
    score: float
    detail: float
    speed: int | None
    idle: bool


@dataclass(frozen=True)
class Rejoin:
    route: tuple[tuple[float, float], ...]
    highway: tuple[tuple[float, float], ...]
    along: float
    lateral: float
    coast: float
    join_m: float = 4.0


def _stationary(first, second):
    if not 75 <= second.ms - first.ms <= 2100:
        raise Uncertain("stale_rest")
    for p in (first, second):
        if (
            p.idle is not True
            or type(p.speed) is not int
            or p.speed != 0
            or not all(math.isfinite(x) for x in (*p.xy, p.heading, p.yaw))
            or len(p.xy) != 2
            or not 0.67 <= p.score <= 1.001
            or not 0.62 <= p.detail <= 1.001
            or abs(wrap(p.heading - p.yaw)) > 11
        ):
            raise Uncertain("unverified_rest")
    if (
        math.dist(first.xy, second.xy) > 0.48
        or abs(wrap(first.heading - second.heading)) > 4.5
        or abs(wrap(first.yaw - second.yaw)) > 3
    ):
        raise Uncertain("unstable_rest")


def _residual_highway(spans, course, along, distance):
    """Preserve existing permission only on the unmodified suffix."""
    answer = []
    previous = 0.0
    for a, b in spans:
        if not (previous <= a < b <= course.length and b - a >= 75):
            raise Uncertain("highway_range")
        previous = b
        # The first four metres join a new start to the original centreline.
        left = max(a, along + 4)
        if b - left >= 75.001:
            start = distance - (course.length - left)
            end = distance - (course.length - b)
            if start >= 0 and end <= distance and end - start >= 75:
                answer.append((float(start), float(end)))
    return tuple(answer)


def coast_distance(speed, samples):
    """Integrate released speedometer readings, never a commanded velocity.

    Times start at the independent release check, slightly after the last fit.
    The estimate is evidence for a longer straight carry, not a new position.
    """
    if (
        type(speed) not in (int, float)
        or not 18 <= speed <= 40
        or not isinstance(samples, (list, tuple))
        or not 4 <= len(samples) <= 9
    ):
        raise Uncertain("invalid_coast")
    t, previous, distance = 0.0, speed, 0.0
    rolling = zeroes = 0
    for i, sample in enumerate(samples):
        if not isinstance(sample, (tuple, list)) or len(sample) != 4:
            raise Uncertain("invalid_coast")
        stamp, v, pressed, visible = sample
        if (
            type(stamp) not in (int, float)
            or not 0.10 <= stamp - t <= (1.05 if i == 0 else 1.35)
            or stamp > 8.0
            or type(v) is not int
            or not 0 <= v <= 40
            or pressed is not False
            or visible is not True
            or v > previous + (3 if i == 0 else 0)
            or previous - v > 16.0 * (stamp - t) + 2.0
        ):
            raise Uncertain("invalid_coast")
        rolling += int(v > 0)
        zeroes += int(v == 0)
        distance += (previous + v) * (stamp - t) / 7.2
        t, previous = stamp, v
    if rolling < 2 or zeroes < 2:
        raise Uncertain("incomplete_coast")
    return distance


def _slow_curve(course, pr, last, first, second, drift):
    """Allow a shorter connection only when almost stationary on a smooth arc."""
    if not (
        last.get("road") == "stop"
        and last.get("meter") == "ocr"
        and last["v"] <= 4
        and last["score"] >= 0.72
        and last["fine"] >= 0.68
        and pr.lateral <= 0.35
        and drift <= 0.75
        and abs(wrap(second.heading - last["dir"])) <= 5
    ):
        return False
    origin = course.at(pr.along)
    mid = course.at(pr.along + 2.0)
    far = course.at(pr.along + 4.0)
    d = np.diff(np.stack([course.at(pr.along + i * 0.5) for i in range(13)]), axis=0)
    if np.min(np.linalg.norm(d, axis=1)) < 0.49:
        return False
    h = np.degrees(np.unwrap(np.arctan2(d[:, 1], d[:, 0])))
    change = np.diff(h)
    # Reject reversals and kinks. The first tangent must still agree with
    # the observed scooter and both observations must admit the same join.
    if not (
        9 <= abs(h[-1] - h[0]) <= 41
        and np.max(np.abs(change)) <= 7.5
        and np.min(np.sign(h[-1] - h[0]) * change) >= -0.75
    ):
        return False
    for p in (first, second):
        if not (
            p.score >= 0.72
            and p.detail >= 0.68
            and abs(wrap(h[0] - p.heading)) <= 17
            and math.dist(p.xy, origin) <= 0.40
            and abs(aim(p.xy, mid, p.heading)) <= 25
            and abs(aim(p.xy, far, p.heading)) <= 34
        ):
            return False
        for t in (0.25, 0.5, 0.75):
            if math.dist(course.at(pr.along + 2 * t), (1 - t) * np.asarray(p.xy) + t * mid) > 0.38:
                return False
    return True


def rejoin(course, last, first, second, *, highway=(), coast_history=None, recover_curve=False):
    """Bound carry by speed and curvature and refuse lateral bumps.

    This is only a geometry decision. A fresh obstacle check and the independent
    Android release/foreground guard still run before starting a new segment.
    """
    _stationary(first, second)
    start = last["s"]
    xy = (last["x"], last["y"])
    v = last["v"]
    heading = last["dir"]
    if (
        last["source"] != "fit"
        or not math.isfinite(heading)
        or v is None
        or not 0 <= v < 48
        or not 0 <= start <= course.length
        or not np.isfinite(xy).all()
        or math.dist(xy, course.at(start)) > 1.85
        or abs(wrap(second.heading - heading)) > 29
    ):
        raise Uncertain("ambiguous_previous")

    # A longer carry is allowed only after a measured direct speed on a
    # straight. Never turn a large side impact into longitudinal travel.
    reach = 6.4
    if last["meter"] == "ocr" and last["score"] >= 0.68 and last["fine"] >= 0.60:
        reach = min(18.5, max(reach, (v / 3.6) ** 2 / (2 * 2.7) + 1.0))
    drift = math.dist(second.xy, xy)
    if drift > reach and coast_history is not None:
        # A clipped map, an inferred speed, a turn or an impact cannot enlarge
        # the bound. Limit the unmeasured interval to 400 ms and 3.5 m.
        if (
            last["meter"] == "ocr"
            and last["score"] >= 0.68
            and last["fine"] >= 0.60
            and abs(last.get("turn", math.inf)) <= 6.0
            and abs(wrap(second.heading - heading)) <= 6.0
            and abs(aim(xy, second.xy, heading)) <= 6.0
        ):
            distance = coast_distance(v, coast_history)
            if distance - 1.25 <= drift:
                reach = min(24.0, distance + min(3.5, 0.40 * v / 3.6 + 0.35))
    if drift > reach:
        raise Uncertain("outside_carry")
    pr = course.project(second.xy, start, reach + 0.5)
    delta = pr.along - start
    if not -0.65 <= delta <= reach + 0.5 or pr.lateral > 1.85 or course.length - pr.along < 11:
        raise Uncertain("outside_rejoin")
    if max(drift, delta) > 6.4:
        if (
            abs(aim(xy, second.xy, heading)) > 12
            or abs(wrap(second.heading - heading)) > 12
            or pr.lateral > 1.25
            or abs(drift - delta) > 0.85
        ):
            raise Uncertain("displaced")
        if any(
            abs(aim(course.at(i), course.at(i + 1.5), heading)) > 12
            for i in np.linspace(start, pr.along, 7)
        ):
            raise Uncertain("curved_carry")
    span = 4.0
    target = course.at(pr.along + span)
    if abs(aim(second.xy, target, second.heading)) > 25:
        if recover_curve is not True or not _slow_curve(course, pr, last, first, second, drift):
            raise Uncertain("rejoin_angle")
        span = 2.0
        target = course.at(pr.along + span)

    # A short rejoin chord must not cut across an inspected corner.
    origin = course.at(pr.along)
    if any(
        math.dist(course.at(pr.along + span * t), origin + t * (target - origin)) > 0.38
        for t in (0.25, 0.5, 0.75)
    ):
        raise Uncertain("corner_cut")
    points = [second.xy, target, *course.points[course.s > pr.along + span + 0.0001]]
    resumed = Course(points, vehicle=True)
    return Rejoin(
        tuple(tuple(map(float, xy)) for xy in resumed.points),
        _residual_highway(highway, course, pr.along, resumed.length),
        float(pr.along),
        float(pr.lateral),
        drift,
        span,
    )
