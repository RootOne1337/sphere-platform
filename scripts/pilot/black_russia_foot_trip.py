"""Join pre-reviewed pedestrian courses after fresh, stationary arrival evidence.

Single-use decision state. No device, input, session or launch functions.
Use the same guarded foreground session for the entire chain. All timestamps
except trace-row ms are host monotonic milliseconds.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from numbers import Real

import numpy as np

from .black_russia_course import Course
from .black_russia_field import Pose
from .black_russia_health import arc_fraction
from .black_russia_pedals import pedals
from .black_russia_radar import Uncertain, mini_angle, register, tile, wrap
from .black_russia_stride import Anchor
from .black_russia_walk import aim


@dataclass(frozen=True)
class WalkFix:
    pose: Pose
    ms: int
    capture_seq: int
    health: float
    radar: bytes = field(repr=False)


@dataclass(frozen=True)
class WalkStart:
    route: tuple[tuple[float, float], ...]
    anchor: Anchor
    last: bool
    expires_ms: int


@dataclass(frozen=True)
class WalkTurn:
    swipe: tuple[int, int, int, int, int]
    seed_yaw: float
    expires_ms: int
    settle_ms: int = 370


def _stamp(*values):
    return all(type(v) is int and v >= 0 for v in values)


def _number(v, lo, hi):
    return isinstance(v, Real) and not isinstance(v, bool) and lo <= v <= hi


def _xy(p):
    return type(p) in (tuple, list) and len(p) == 2 and all(_number(v, -3400, 3400) for v in p)


def _fix(f):
    if not isinstance(f, WalkFix) or not isinstance(f.pose, Pose):
        raise Uncertain("unverified_walk")
    p = f.pose
    if not (
        _stamp(f.ms, f.capture_seq)
        and _number(f.health, 0.24, 1)
        and _xy(p.xy)
        and _number(p.yaw, -180, 180)
        and _number(p.arrow, -180, 180)
        and _number(p.luma, 0.675, 1.001)
        and _number(p.detail, 0.655, 1.001)
        and p.broad is False
        and type(f.radar) is bytes
        and len(f.radar) == 234 * 234 * 3
    ):
        raise Uncertain("unverified_walk")
    roi = np.frombuffer(f.radar, np.uint8).reshape((234, 234, 3))
    if abs(wrap(mini_angle(roi) + p.yaw - 180 - p.arrow)) > 0.15:
        raise Uncertain("wrong_walk_pose")
    return roi


def read_walk(frame, pose, ms, *, capture_seq, world_hud, neutral, clear_path) -> WalkFix:
    """Bind one local acquire=True fit to its guarded native capture.

    The caller must attest focus and the unobstructed walking scene, including
    traffic and the safety of the next crossing. A map fit alone cannot do so.
    """
    health = arc_fraction(frame)
    if not (
        world_hud is True
        and neutral is True
        and clear_path is True
        and isinstance(pose, Pose)
        and _xy(pose.xy)
        and _number(health, 0.24, 1)
        and not pedals(frame)
    ):
        raise Uncertain("walk_hud_changed")
    frozen = Pose(tuple(pose.xy), pose.yaw, pose.luma, pose.detail, pose.arrow, pose.broad)
    fix = WalkFix(frozen, ms, capture_seq, health, tile(frame).tobytes())
    _fix(fix)
    return fix


def _pair(a, b, after, now):
    first, second = _fix(a), _fix(b)
    if not (
        _stamp(after, now)
        and after < a.ms
        and b.capture_seq == a.capture_seq + 1
        and 75 <= b.ms - a.ms <= 1100
        and 0 <= now - b.ms <= 500
        and now - after <= 4200
    ):
        raise Uncertain("stale_walk_pair")
    p, q = a.pose, b.pose
    if (
        math.dist(p.xy, q.xy) > 0.46
        or abs(wrap(p.yaw - q.yaw)) > 1.1
        or abs(wrap(p.arrow - q.arrow)) > 3
    ):
        raise Uncertain("moving_settle")
    # Independent captures can have identical pixels when the player is still.
    shift = register(first, second, 0, 12)
    if abs(shift.angle) > 1.1 or math.hypot(*shift.translation) > 0.55:
        raise Uncertain("moving_radar")


def _layout(courses, approved):
    if not (
        approved is True
        and type(courses) in (tuple, list)
        and 2 <= len(courses) <= 8
        and all(type(c) is Course for c in courses)
        and sum(len(c.points) for c in courses) <= 2048
    ):
        raise Uncertain("unreviewed_trip")
    # Snapshot all vertices under the pedestrian Course budget, including any
    # originally constructed with a different profile.
    routes = tuple(Course(c.points) for c in courses)
    if any(math.dist(a.points[-1], b.points[0]) > 0.46 for a, b in zip(routes, routes[1:])):
        raise Uncertain("discontinuous_trip")
    # Test the stitched line for reversals, returns and non-neighbour crossings.
    # The original approved vertices are preserved verbatim for the driver.
    p = np.concatenate([routes[0].points, *(c.points[1:] for c in routes[1:])])
    d = np.diff(p, axis=0)
    if np.any(np.linalg.norm(d, axis=1) < 0.0001):
        raise Uncertain("loop_trip")
    angles = np.rad2deg(np.arctan2(d[:, 1], d[:, 0]))
    if np.any(np.abs((np.diff(angles) + 180) % 360 - 180) > 145):
        raise Uncertain("loop_trip")

    def cross(a, b):
        return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]

    low, high = np.minimum(p[1:], p[:-1]), np.maximum(p[1:], p[:-1])
    for i, v in enumerate(d[:-2]):
        j = i + 2
        a, b = p[j:-1], p[j + 1 :]
        overlap = ((low[i] <= high[j:]) & (low[j:] <= high[i])).all(axis=1)
        if np.any(
            overlap
            & (cross(v, a - p[i]) * cross(v, b - p[i]) <= 0)
            & (cross(d[j:], p[i] - a) * cross(d[j:], p[i + 1] - a) <= 0)
        ):
            raise Uncertain("loop_trip")
    return routes


def _same(route, course):
    return (
        type(route) in (list, tuple)
        and len(route) == len(course.points)
        and all(_xy(p) for p in route)
        and np.array_equal(route, course.points)
    )


def _history(leg, course, anchor, previous_ms):
    rows, test = leg.get("trace"), leg.get("test")
    if not (
        leg.get("status") == "arrived"
        and leg.get("blocking_panel") is None
        and leg.get("arrival_panel") is None
        and leg.get("motion_status") is None
        and _same(leg.get("route"), course)
        and leg.get("length") == round(course.length, 3)
        and type(rows) is list
        and 5 <= len(rows) <= 1800
        and leg.get("missing") == []
        and type(leg.get("scene")) is list
        and type(test) is dict
        and test.get("trial_state") == "released"
        and test.get("frames") == str(len(rows))
        and test.get("moves") == str(len(rows) - 3)
    ):
        raise Uncertain("unverified_walk_release")
    for i, row in enumerate(rows):
        if not (
            type(row) is dict
            and _stamp(row.get("seq"), row.get("ms"))
            and row["seq"] == i
            and row["ms"] > previous_ms
            and row.get("source") in (None, "fit")
            and _number(row.get("score"), 0.001, 1.001)
            and _number(row.get("fine"), 0.001, 1.001)
            and _number(row.get("yaw"), -180, 180)
            and _number(row.get("s"), 0, course.length + 0.001)
            and _number(row.get("off"), 0, 2.25)
            and _xy((row.get("x"), row.get("y")))
        ):
            raise Uncertain("broken_walk_trace")
        xy = (row["x"], row["y"])
        if abs(math.dist(xy, course.at(row["s"])) - row["off"]) > 0.07:
            raise Uncertain("foreign_walk_trace")
        if i <= 2:
            if math.dist(xy, course.points[0]) > 2.0 or (
                anchor
                and (math.dist(xy, anchor.xy) > 1.65 or abs(wrap(row["yaw"] - anchor.yaw)) > 5)
            ):
                raise Uncertain("wrong_start")
        if i:
            prev = rows[i - 1]
            dt = row["ms"] - prev["ms"]
            moved = math.dist(xy, (prev["x"], prev["y"]))
            if not (
                0 < dt <= 720
                and moved <= (0.77 if i <= 2 else min(4.05, 1.08 + dt * 0.0059))
                and abs(wrap(row["yaw"] - prev["yaw"])) <= 6
                and -3.001 <= row["s"] - prev["s"] <= min(7, max(3, moved + 1.6)) + 0.002
            ):
                raise Uncertain("walk_jump")
        if i < 2 or i == len(rows) - 1:
            if "cmd" in row or "period" in row:
                raise Uncertain("invalid_walk_controls")
        elif not (
            type(row.get("cmd")) is int
            and abs(row["cmd"]) <= (1400 if i == 2 else 2100)
            and type(row.get("period")) is int
            and row["period"] in (180, 335)
            and (i == 2 or abs(row["cmd"] - prev["cmd"]) <= 360)
        ):
            raise Uncertain("invalid_walk_controls")
    last = rows[-1]
    seq = -1
    for event in leg["scene"]:
        if not (
            type(event) in (tuple, list)
            and len(event) == 3
            and _stamp(*event)
            and seq < event[0] < len(rows)
            and event[2] == 1
            and rows[event[0]]["ms"] == event[1]
            and event[1] < last["ms"] - 520
        ):
            raise Uncertain("walk_threat")
        seq = event[0]
    final = leg.get("final")
    if not (
        _xy(final)
        and _number(leg.get("error_m"), 0, 1.35)
        and math.dist(final, course.points[-1]) <= 1.35
        and round(math.dist(final, course.points[-1]), 3) == leg["error_m"]
        and math.dist(final, (last["x"], last["y"])) <= 2.7 + 0.55
        and course.length - last["s"] <= 1.561
        and last["off"] < 1.3
        and last["score"] >= 0.65
        and last["fine"] >= 0.62
    ):
        raise Uncertain("unverified_walk_finish")
    return Anchor(tuple(final), last["yaw"]), last["ms"]


def _arrival(report, course, anchor, previous_ms):
    if not (
        type(report) is dict
        and report.get("status") == "arrived"
        and report.get("blocking_panel") is None
        and report.get("arrival_panel") is None
        and report.get("motion_status") is None
        and "refusal" in report
        and report["refusal"] is None
        and _number(report.get("seconds"), 0.62, 130)
        and type(report.get("legs")) is list
        and len(report["legs"]) == 1
        and type(report["legs"][0]) is dict
        and report.get("transitions") == []
        and ("route" not in report or _same(report["route"], course))
    ):
        raise Uncertain("unfinished_walk")
    leg = report["legs"][0]
    result, device_ms = _history(leg, course, anchor, previous_ms)
    if report["seconds"] * 1000 < device_ms - leg["trace"][0]["ms"] + 619:
        raise Uncertain("walk_clock")
    return result, device_ms


def _direction(course, p):
    if math.dist(p.xy, course.points[0]) > 2:
        raise Uncertain("wrong_start")
    pr = course.project(p.xy, 0, 3)
    if pr.lateral > 0.78 or course.length - pr.along < 2.25:
        raise Uncertain("no_walk_room")
    # Match the first normal Driver target on a clear path. Also check the
    # five-metre direction used for a fresh stationary pedestrian rejoin.
    s = pr.along
    point, near, far = course.at(s), course.at(s + 5), course.at(s + 13)
    curve = abs(aim(point, far, aim(point, near, 0)))
    look = 4.8 if curve > 1.3 or pr.lateral > 0.45 else 9.0
    return aim(p.xy, course.at(s + look), p.yaw), aim(p.xy, near, p.yaw)


class FootTrip:
    """One linear sequence. Any refusal permanently closes this instance."""

    def __init__(self, courses, *, approved=False):
        self._courses = _layout(courses, approved)
        self._index = 0
        self._stage = "arrival"
        self._device_ms = -1
        self._capture_seq = -1
        self._anchor = None
        self._issued = None

    def cancel(self):
        """Close on any external veto, exception or interrupted capture."""
        self._stage = "closed"

    def _enter(self, expected):
        old = self._stage
        self.cancel()
        if old != expected:
            raise Uncertain("walk_sequence")

    def arrived(self, report, *, released_ms, now_ms) -> Anchor | None:
        """Consume exactly one fresh follow return, after its release and finish checks."""
        self._enter("arrival")
        if not (_stamp(released_ms, now_ms) and 0 <= now_ms - released_ms <= 500):
            raise Uncertain("stale_walk_release")
        anchor, end = _arrival(report, self._courses[self._index], self._anchor, self._device_ms)
        if self._issued is not None:
            # follow.seconds is rounded to milliseconds. Its start must fit
            # inside the same short-lived authorization as the external launch.
            inferred_start = released_ms - report["seconds"] * 1000
            if not self._issued - 1 <= inferred_start <= self._expires + 1:
                raise Uncertain("walk_clock")
        self._device_ms = end
        self._index += 1
        if self._index == len(self._courses):
            return None
        self._release = now_ms
        self._final = anchor
        self._stage = "prepare"
        return anchor

    def _angles(self, a, b):
        values = []
        for fix in (a, b):
            if math.dist(self._final.xy, fix.pose.xy) > 0.55:
                raise Uncertain("shift_after_release")
            values.extend(_direction(self._courses[self._index], fix.pose))
        return values

    def _start(self, b, now):
        course = self._courses[self._index]
        self._anchor = Anchor(tuple(b.pose.xy), b.pose.yaw)
        self._issued = now
        self._capture_seq = b.capture_seq
        result = WalkStart(
            tuple(tuple(map(float, p)) for p in course.points),
            self._anchor,
            self._index + 1 == len(self._courses),
            b.ms + 500,
        )
        self._expires = result.expires_ms
        self._stage = "arrival"
        return result

    def prepare(self, a, b, *, now_ms) -> WalkStart | WalkTurn:
        """Validate two new pedestrian frames. At most one pan may be proposed."""
        self._enter("prepare")
        _pair(a, b, self._release, now_ms)
        if a.capture_seq <= self._capture_seq or any(
            abs(wrap(f.pose.yaw - self._final.yaw)) > 5 for f in (a, b)
        ):
            raise Uncertain("shift_after_release")
        angles = self._angles(a, b)
        if max(map(abs, angles)) <= 12:
            return self._start(b, now_ms)
        delta = angles[2]
        if not 12 < abs(delta) <= 145 or any(
            abs(v) > 145 or abs(wrap(v - delta)) > 12 for v in angles
        ):
            raise Uncertain("unsafe_walk_turn")
        dx = round(-delta / 0.292)
        if not 1 <= abs(dx) <= 536:
            raise Uncertain("unsafe_walk_turn")
        x = 1180 if dx > 0 else 1440
        swipe = (x, 510, x + dx, 510, max(260, round(abs(dx) * 1.12)))
        self._plan = WalkTurn(swipe, wrap(b.pose.yaw - dx * 0.292), b.ms + 500)
        self._before = b
        self._issued = now_ms
        self._stage = "turn"
        return self._plan

    def turned(self, c, d, *, applied, started_ms, ended_ms, now_ms) -> WalkStart:
        """Validate one actual camera-only gesture and two fresh stationary observations."""
        self._enter("turn")
        plan, b = self._plan, self._before
        if not (
            type(applied) in (tuple, list)
            and _stamp(*applied)
            and tuple(applied) == plan.swipe
            and _stamp(started_ms, ended_ms, now_ms)
            and self._issued <= started_ms <= plan.expires_ms
            and plan.swipe[4] <= ended_ms - started_ms <= plan.swipe[4] + 800
        ):
            raise Uncertain("wrong_walk_turn")
        _pair(c, d, ended_ms + plan.settle_ms - 1, now_ms)
        if (
            c.capture_seq <= b.capture_seq
            or now_ms - self._issued > 4200
            or any(math.dist(b.pose.xy, f.pose.xy) > 0.46 for f in (c, d))
        ):
            raise Uncertain("walk_turn_displacement")
        before, after = _fix(b), _fix(d)
        by_arrow = wrap(mini_angle(after) - mini_angle(before))
        shift = register(before, after, by_arrow, 21)
        yaw = wrap(b.pose.yaw - d.pose.yaw)
        expected = (plan.swipe[2] - plan.swipe[0]) * 0.292
        if not (
            yaw * expected > 0
            and abs(wrap(by_arrow - expected)) <= 40
            and abs(wrap(shift.angle - by_arrow)) <= 8
            and abs(wrap(shift.angle - yaw)) <= 2.6
            and math.hypot(*shift.translation) <= 2.6
            and abs(wrap(d.pose.yaw - plan.seed_yaw)) <= 12
        ):
            raise Uncertain("walk_rotation_disagreement")
        if max(map(abs, self._angles(c, d))) > 12:
            raise Uncertain("new_turn")
        return self._start(d, now_ms)
