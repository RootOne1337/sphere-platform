"""Plan a new low-speed local merge after a displacement, without actuation.

The caller supplies a reviewed directed road, an independently measured new
origin and a static corridor survey. A plan alone cannot confirm a launch.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real

import numpy as np

from .black_russia_course import Course
from .black_russia_network_geometry import NoRoute
from .black_russia_radar import Uncertain, wrap
from .black_russia_rejoin import AtRest, _stationary
from .black_russia_road_speeds import RoadSpeeds
from .black_russia_shoulder import _measure
from .black_russia_walk import aim

# Clearance of the centreline plus an enclosure for arc and Bézier chords.
_CLEAR = 1.68
_ENVELOPE = _CLEAR + 0.025


@dataclass(frozen=True)
class RecoveryArc:
    """Fresh geometry. Add link_m only after merge_m to map back to the source."""

    speeds: RoadSpeeds
    heading: float
    floor_z: float
    side_m: float
    radius_m: float
    turn_deg: float
    merge_m: float
    link_m: float
    checked_index: int
    minimum_sample_m: float

    @property
    def checked_m(self):
        return float(self.speeds.samples[self.checked_index, 2])

    @property
    def approach(self):
        return self.speeds.samples[: self.checked_index + 1, :2]


@dataclass(frozen=True)
class SweptContact:
    """World metres. The disk swept from start to end must enclose all forecast
    positions, body extent and uncertainty up to the view's valid_until_ms.
    Include the observed and possible ego offsets from the planned line.
    """

    start: tuple[float, float]
    end: tuple[float, float]
    radius_m: float


@dataclass(frozen=True)
class ArcTraffic:
    """Fresh, independent coverage of this approach including possible entrants.

    Missing, occluded or unbounded traffic must set complete=False. An empty
    detector output alone cannot establish complete coverage.
    """

    plan: RecoveryArc
    ms: int
    valid_until_ms: int
    through_m: float
    complete: bool
    contacts: tuple[SweptContact, ...] | None


def _finite(*values):
    return all(isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v) for v in values)


def _point(xy):
    return (
        (
            isinstance(xy, (tuple, list))
            and len(xy) == 2
            or isinstance(xy, np.ndarray)
            and xy.shape == (2,)
        )
        and _finite(*xy)
        and max(map(abs, xy)) <= 3500
    )


def _axis(angle):
    rad = math.radians(angle)
    return np.array([math.cos(rad), math.sin(rad)])


def _degrees(axis):
    return math.degrees(math.atan2(axis[1], axis[0]))


def _station(a, xy, station):
    if not 2 <= station <= a[-1, 2] - 34:
        raise NoRoute("arc_station")
    # Keep a supplied local station. Do not select another branch of the road.
    i = int(np.searchsorted(a[:, 2], station)) - 1
    d = a[i + 1, :2] - a[i, :2]
    axis = d / np.linalg.norm(d)
    source = a[i, :2] + (station - a[i, 2]) * axis
    delta = xy - source
    side = float(delta @ (axis[::-1] * [1, -1]))
    if abs(delta @ axis) > 0.75 or abs(side) > 4.5:
        raise NoRoute("arc_projection")
    return _degrees(axis), side


def _curve(xy, heading, end, exit_axis, turn, radius):
    sign = np.sign(turn)
    # Even the largest 6.6 m arc deviates from a 9 degree chord by
    # less than 0.021 m. The cubic uses max |B''| / (8 * n**2) below.
    count = math.ceil(abs(turn) / 9)
    angle = np.radians(np.linspace(heading, heading + turn, count + 1))
    normal = np.column_stack((np.sin(angle), -np.cos(angle)))
    arc = xy + sign * radius * (normal - normal[0])
    tail = arc[-1]
    span = math.dist(tail, end)
    if not 7 <= span <= 20:
        return None
    ctrl = np.array(
        [tail, tail + 0.40 * span * _axis(heading + turn), end - 0.30 * span * exit_axis, end]
    )
    d1 = 3 * np.diff(ctrl, axis=0)
    d2 = 2 * np.diff(d1, axis=0)
    second = np.linalg.norm(d2, axis=1).max()
    # Every derivative is a convex combination of derivative control points.
    # A positive lower bound in the chord direction excludes loops and cusps.
    speed = (d1 @ ((end - tail) / span)).min()
    if speed <= 0 or second / (speed * speed) > 1 / 5.3:
        return None
    n = math.ceil(max(np.linalg.norm(d1, axis=1).max() / 1.10, math.sqrt(second / (8 * 0.025))))
    t = np.linspace(0.0, 1.0, n + 1)[1:, None]
    mid = (
        (1 - t) ** 3 * tail
        + 3 * t * (1 - t) ** 2 * ctrl[1]
        + 3 * t * t * (1 - t) * ctrl[2]
        + t**3 * end
    )
    return np.vstack([arc, mid]), second / (speed * speed), len(arc)


def _choices(a, xy, heading, station):
    tangent, side = _station(a, xy, station)
    delta = wrap(tangent - heading)
    if not 22 <= abs(delta) <= 61:
        raise NoRoute("arc_heading")
    direction = np.sign(delta)
    offset = direction * side
    reach = 15 + 1.5 * max(offset, 0)
    first = int(np.searchsorted(a[:, 2], station)) - 1
    for radius, extra, bias in (
        (5.5, 0, 0),
        (6.0, 0, 0),
        (6.6, 0, 0),
        (5.5, 2, -4),
        (5.5, -2, 4),
        (6.0, 2, -4),
    ):
        j = int(np.argmin(abs(a[:, 2] - (station + reach + extra))))
        end = a[j, :2]
        exit_axis = a[j + 1, :2] - end
        exit_axis /= np.linalg.norm(exit_axis)
        if abs(wrap(_degrees(exit_axis) - tangent)) > 20:
            continue
        rad = math.radians(abs(delta))
        sideways = offset + radius * (1 - math.cos(rad))
        available = a[j, 2] - station - radius * math.sin(rad)
        over = np.clip(1.4 * math.degrees(math.atan2(sideways, available)) + bias, -15, 29)
        turn = float(delta + direction * over)
        if not 15 <= abs(turn) <= 82:
            continue
        choice = _curve(xy, heading, end, exit_axis, turn, radius)
        if choice is None:
            continue
        line, curvature, count = choice
        merge = len(line) - 1
        tail = int(np.searchsorted(a[:, 2], a[j, 2] + 7.95))
        # A chord across an unseen corner or hairpin is never a re-entry.
        skipped = np.diff(a[first : tail + 1, :2], axis=0)
        if np.any(
            skipped @ _axis(tangent) < math.cos(math.radians(33)) * np.linalg.norm(skipped, axis=1)
        ):
            continue
        review = np.vstack([line, a[j + 1 : tail + 1, :2]])
        course = Course(review, vehicle=True)
        if (
            abs(aim(xy, course.at(4), heading)) > 24
            or np.min(np.diff(review, axis=0) @ _axis(tangent)) <= 0
        ):
            continue
        yield review, tail, merge, side, turn, radius, count, curvature


def _survey(review, floor_z, pavement, covered):
    # Point tests alone can skip a narrow seam. Require the complete swept
    # chord on the measured floor, including both endpoints and the exit.
    minimum = math.inf
    previous = None
    for a, b in zip(review, review[1:]):
        length = math.dist(a, b)
        n = max(1, math.ceil(length / 0.05))
        for i in range(0 if previous is None else 1, n + 1):
            x, y = a + (b - a) * (i / n)
            hit = _measure(pavement, (float(x), float(y), floor_z))
            if hit.clear_radius < _ENVELOPE:
                raise NoRoute("arc_clearance")
            if previous is not None and abs(hit.floor_z - previous) > 0.35 + 0.28 * length / n:
                raise NoRoute("arc_step")
            if previous is None:
                start = (float(a[0]), float(a[1]), float(hit.floor_z))
            previous = hit.floor_z
            minimum = min(minimum, hit.clear_radius)
        end = (float(b[0]), float(b[1]), float(previous))
        if covered(start, end, _ENVELOPE) is not True:
            raise NoRoute("arc_gap")
        start = end
    return float(minimum)


def _speeds(a, station, review, tail, merge, radius, count, curvature):
    # Keep every original point from the merge onwards. Protect even a
    # one-sample speed restriction inside the replaced part of the road.
    j = tail - (len(review) - 1 - merge)
    xy = np.vstack([review[:merge], a[j:, :2]])
    along = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
    old = max(0, int(np.searchsorted(a[:, 2], station)) - 1)
    cap = np.r_[np.full(merge, a[old : j + 1, 3].min()), a[j:, 3]]
    stop = len(review)
    cap[:stop] = np.minimum(
        cap[:stop],
        np.interp(along[:stop], [0, 1.4, 4, 7, 12, 16, 24, 28], [0, 10, 11, 12, 15, 16, 19, 21]),
    )
    cap[:count] = np.minimum(cap[:count], 3.6 * math.sqrt(2.4 * radius))
    cap[count - 1 : merge + 1] = np.minimum(
        cap[count - 1 : merge + 1], 3.6 * math.sqrt(2.4 / max(curvature, 1e-8))
    )
    # Propagate lower launch/turn limits. Leave all stricter suffix limits intact.
    accel, brake = 2 * 1.7 * along, 2 * 2.2 * along
    squared = np.minimum.accumulate((cap / 3.6) ** 2 - accel) + accel
    squared = np.minimum.accumulate((squared + brake)[::-1])[::-1] - brake
    cap = np.minimum(cap, 3.6 * np.sqrt(np.maximum(0, squared)))
    speeds = RoadSpeeds(np.column_stack([xy, along, cap]))
    speeds.section(Course(review, vehicle=True), start=0.0)
    return speeds, float(a[j, 2] - along[merge])


def plan_recovery_arc(
    source: RoadSpeeds, xy, heading, *, station, floor_z, pavement, covered
) -> RecoveryArc:
    """Plan from a new measured XY and heading in degrees counterclockwise from +X.

    station is an independently verified station in the original directed road.
    pavement(x,y,z) returns shoulder.Pavement. covered(a_xyz,b_xyz,radius_m)
    must certify the whole chord on the same permitted carriageway, its floor,
    lateral obstruction clearance, water exclusion and 2 m of headroom.
    A map trace or isolated ground samples cannot supply that certificate.
    """
    if not (
        isinstance(source, RoadSpeeds)
        and _point(xy)
        and _finite(heading, station, floor_z)
        and abs(heading) <= 180
        and callable(pavement)
        and callable(covered)
    ):
        raise NoRoute("invalid_arc")
    a = source.samples
    last = None
    for review, tail, merge, side, turn, radius, count, curvature in _choices(
        a, np.asarray(xy, dtype=float), heading, station
    ):
        try:
            clearance = _survey(review, floor_z, pavement, covered)
            speeds, link = _speeds(a, station, review, tail, merge, radius, count, curvature)
        except NoRoute as exc:
            last = exc
            continue
        return RecoveryArc(
            speeds,
            float(heading),
            float(floor_z),
            side,
            radius,
            turn,
            float(speeds.samples[merge, 2]),
            link,
            len(review) - 1,
            clearance,
        )
    raise last or NoRoute("no_recovery_arc")


def check_recovery_span(
    plan: RecoveryArc,
    previous_xy,
    xy,
    *,
    along_m,
    pavement,
    covered,
) -> float:
    """Recheck a short observed chord, including any departure from the plan.

    Supply consecutive verified positions and the previous local station.
    Returns the new projected station. Geometry only, with no speed inference,
    stale-frame allowance or permission to continue without fresh traffic.
    """
    if not (
        isinstance(plan, RecoveryArc)
        and _point(previous_xy)
        and _point(xy)
        and _finite(along_m)
        and 0 <= along_m <= plan.checked_m
        and math.dist(previous_xy, xy) <= 2.4
        and callable(pavement)
        and callable(covered)
    ):
        raise Uncertain("arc_span")
    course = Course(plan.approach, vehicle=True)
    step = course.project(xy, along_m, 2.7)
    if (
        math.dist(previous_xy, course.at(along_m)) > 0.90
        or step.lateral > 0.90
        or step.along < along_m - 0.15
    ):
        raise Uncertain("arc_span")
    _survey(np.array([previous_xy, xy], dtype=float), plan.floor_z, pavement, covered)
    return step.along


def _separation(line, start, end):
    """Minimum distance between the entire polyline and a closed segment."""
    a, b = line[:-1], line[1:]
    d = b - a
    u, v = np.asarray(start, dtype=float), np.asarray(end, dtype=float)
    e = v - u

    def cross(x, y):
        return x[..., 0] * y[..., 1] - x[..., 1] * y[..., 0]

    # Opposite sides on both supporting lines imply an interior intersection.
    # Collinear and zero-length contacts fall through to endpoint projections.
    if np.any((cross(d, u - a) * cross(d, v - a) < 0) & (cross(e, a - u) * cross(e, b - u) < 0)):
        return 0.0

    def distance(x, p, delta):
        t = np.clip(
            np.sum((x - p) * delta, axis=-1) / np.maximum(1e-15, np.sum(delta * delta, axis=-1)),
            0,
            1,
        )
        return float(np.linalg.norm(x - p - t[..., None] * delta, axis=-1).min())

    return min(distance(u, a, d), distance(v, a, d), distance(line, u, e))


def _traffic(plan, view, now_ms, healthy, max_age):
    if not (
        healthy is True
        and isinstance(plan, RecoveryArc)
        and isinstance(view, ArcTraffic)
        and view.plan is plan
        and type(now_ms) is int
        and type(view.ms) is int
        and type(view.valid_until_ms) is int
        and view.ms >= 0
        and 0 <= now_ms - view.ms <= max_age
        and now_ms + 2000 <= view.valid_until_ms <= view.ms + 5000
        and view.complete is True
        and _finite(view.through_m)
        and view.through_m >= plan.checked_m
        and isinstance(view.contacts, tuple)
        and len(view.contacts) <= 128
    ):
        raise Uncertain("arc_traffic_unknown")
    for item in view.contacts:
        if not (
            isinstance(item, SweptContact)
            and _point(item.start)
            and _point(item.end)
            and _finite(item.radius_m)
            and item.radius_m >= 0.2
        ):
            raise Uncertain("arc_traffic_unknown")
        if _separation(plan.approach, item.start, item.end) <= _ENVELOPE + item.radius_m:
            raise Uncertain("arc_encounter")
    return True


def check_recovery_traffic(plan: RecoveryArc, view: ArcTraffic, *, now_ms: int, healthy: bool):
    """Veto any possible meeting over the available forecast, even between knots.

    Require a new verification at each observation. This short horizon and
    static arc never replace the normal foreground, brake or traffic checks.
    """
    return _traffic(plan, view, now_ms, healthy, 250)


def confirm_recovery_arc(
    plan: RecoveryArc,
    first: AtRest,
    second: AtRest,
    *,
    before: ArcTraffic,
    after: ArcTraffic,
    now_ms: int,
    healthy: bool,
    released: bool,
):
    """Require two distinct, trusted rest observations and verified input release.

    Caller must supply fresh direct pose and primary gauge measurements from
    the same session and invalidate this decision on any intervening change.
    """
    if not (
        released is True
        and healthy is True
        and isinstance(plan, RecoveryArc)
        and isinstance(first, AtRest)
        and isinstance(second, AtRest)
        and isinstance(before, ArcTraffic)
        and isinstance(after, ArcTraffic)
        and type(first.ms) is int
        and type(second.ms) is int
        and first.ms == before.ms
        and second.ms == after.ms
        and 75 <= second.ms - first.ms <= 350
    ):
        raise Uncertain("arc_start")
    for p in (first, second):
        if not (
            _point(p.xy)
            and _finite(p.score, p.detail, p.heading, p.yaw)
            and max(abs(p.heading), abs(p.yaw)) <= 180
            and p.score >= 0.72
            and p.detail >= 0.65
            and math.dist(p.xy, plan.approach[0]) <= 0.15
            and abs(wrap(p.heading - plan.heading)) <= 1.75
        ):
            raise Uncertain("arc_start")
    _stationary(first, second)
    _traffic(plan, before, now_ms, healthy, 500)
    check_recovery_traffic(plan, after, now_ms=now_ms, healthy=healthy)
    return True
