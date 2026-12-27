"""One camera-only proposal after a verified stationary road stop.

All clocks except trace-row ms are host monotonic milliseconds. No device,
input, traffic or launch API. The caller owns an atomic one-attempt latch
for the released trial and must guard the foreground across the entire turn.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from numbers import Real

import cv2
import numpy as np

from .black_russia_course import Course
from .black_russia_field import Pose
from .black_russia_gauge import read_frame
from .black_russia_pedals import active, out_of_fuel, pedals
from .black_russia_radar import Uncertain, mini_angle, register, tile, wrap
from .black_russia_rejoin import AtRest, Rejoin, rejoin
from .black_russia_transport import PROBE, STOP
from .black_russia_walk import aim


@dataclass(frozen=True)
class ViewFix:
    """One direct zero from read_idle, with a copy of the small raw radar."""

    rest: AtRest
    capture_seq: int
    radar: bytes = field(repr=False)


@dataclass(frozen=True)
class ViewPlan:
    dx: int
    issued_ms: int
    release_ms: int
    before: tuple[ViewFix, ViewFix] = field(repr=False)
    binding: tuple = field(repr=False)

    @property
    def seed_yaw(self):
        """Search seed only. Discard if the post-turn map cannot be fitted."""
        return wrap(self.before[1].rest.yaw - self.dx * 0.292)

    @property
    def duration_ms(self):
        return 242

    @property
    def swipe(self):
        return 1290, 510, 1290 + self.dx, 510, self.duration_ms

    @property
    def settle_ms(self):
        return 420


def _stamp(*values):
    return all(type(v) is int and v >= 0 for v in values)


def _number(v, lo, hi):
    return isinstance(v, Real) and not isinstance(v, bool) and lo <= v <= hi


def _xy(p):
    return type(p) in (tuple, list) and len(p) == 2 and all(_number(v, -4000, 4000) for v in p)


def _check_fix(fix):
    if not isinstance(fix, ViewFix) or not isinstance(fix.rest, AtRest):
        raise Uncertain("invalid_view")
    p = fix.rest
    if not (
        _stamp(p.ms, fix.capture_seq)
        and _xy(p.xy)
        and _number(p.yaw, -180, 180)
        and _number(p.heading, -180, 180)
        and _number(p.score, 0.72, 1.001)
        and _number(p.detail, 0.68, 1.001)
        and p.idle is True
        and type(p.speed) is int
        and p.speed == 0
        and type(fix.radar) is bytes
        and len(fix.radar) == 234 * 234 * 3
    ):
        raise Uncertain("invalid_view")
    roi = np.frombuffer(fix.radar, np.uint8).reshape((234, 234, 3))
    if abs(wrap(p.yaw + mini_angle(roi) - 90 - p.heading)) > 0.15:
        raise Uncertain("view_heading")
    return roi


def read_idle(frame, pose, ms, *, capture_seq, foreground, clear_hud, neutral) -> ViewFix:
    """Measure an independent native snapshot with a unique, same-frame stopped fit.

    The caller checks focus, absence of overlays and neutral controls on the
    same capture. Checking the accelerator alone cannot establish neutrality.
    """
    if not (
        foreground is True
        and clear_hud is True
        and neutral is True
        and isinstance(frame, np.ndarray)
        and frame.shape == (1080, 1920, 3)
        and frame.dtype == np.uint8
        and type(pose) is Pose
        and pose.broad is False
        and _xy(pose.xy)
        and _number(pose.arrow, -180, 180)
        and pedals(frame)
        and not active(frame)
        and not out_of_fuel(frame)
    ):
        raise Uncertain("unverified_view")
    # Reject an obscured camera strip even if the two pedals remain visible.
    strip = cv2.cvtColor(frame[450:571, 1150:1431], cv2.COLOR_BGR2GRAY)
    if strip.std() < 8 or (strip < 24).mean() > 0.45 or (strip > 230).mean() > 0.18:
        raise Uncertain("view_occluded")
    p = AtRest(
        ms,
        tuple(pose.xy),
        wrap(pose.arrow + 90),
        pose.yaw,
        pose.luma,
        pose.detail,
        read_frame(frame),
        True,
    )
    fix = ViewFix(p, capture_seq, tile(frame).tobytes())
    _check_fix(fix)
    return fix


def _pair(first, second, *, barrier, now):
    a, b = _check_fix(first), _check_fix(second)
    p, q = first.rest, second.rest
    if not (
        _stamp(barrier, now)
        and barrier < p.ms
        and 75 <= q.ms - p.ms <= 1100
        and 0 <= now - q.ms <= 500
        and second.capture_seq == first.capture_seq + 1
    ):
        raise Uncertain("stale_view")
    if (
        math.dist(p.xy, q.xy) > 0.20
        or abs(wrap(p.heading - q.heading)) > 2.0
        or abs(wrap(p.yaw - q.yaw)) > 0.8
    ):
        raise Uncertain("moving_view")
    # Traffic may alter the full frame. Even byte-identical radar tiles are
    # possible in separate stationary captures. Verify their map registration.
    fit = register(a, b, 0, 12)
    if not (fit.score >= 0.64 and abs(fit.angle) <= 0.8 and math.hypot(*fit.translation) <= 0.5):
        raise Uncertain("moving_radar")


def _released(report, course):
    if type(report) is not dict or type(course) is not Course:
        raise Uncertain("missing_stop")
    test, rows, history = (report.get(k) for k in ("test", "trace", "stationary_check"))
    if not (
        report.get("status") == "road_obstacle"
        and type(test) is dict
        and test.get("trial_state") == "released"
        and test.get("gas_state") == "off"
        and report.get("release_check", "off") == "off"
        and type(report.get("gaps")) is list
        and not report["gaps"]
        and type(rows) is list
        and 6 <= len(rows) <= 1800
        and test.get("frames") == str(len(rows))
        and test.get("moves") == str(len(rows) - 3)
        and type(history) is list
        and 2 <= len(history) <= 9
    ):
        raise Uncertain("unverified_release")
    stamp = 0.0
    for i, reading in enumerate(history):
        if not (
            type(reading) in (tuple, list)
            and len(reading) == 4
            and _number(reading[0], 0, 8)
            and 0.10 <= reading[0] - stamp <= 1.5
            and type(reading[1]) is int
            and 0 <= reading[1] <= 5
            and reading[2] is False
            and reading[3] is True
            and (i < len(history) - 2 or reading[1] == 0)
            and (i == 0 or reading[1] <= history[i - 1][1])
        ):
            raise Uncertain("unverified_release")
        stamp = reading[0]
    route = report.get("route")
    if not (
        type(route) in (list, tuple)
        and len(route) == len(course.points)
        and all(_xy(p) for p in route)
        and np.array_equal(course.points, route)
    ):
        raise Uncertain("foreign_route")
    original = Course(route, vehicle=True)
    for i, row in enumerate(rows):
        if not (
            type(row) is dict
            and _stamp(row.get("ms"))
            and (i == 0 or 0 < row["ms"] - rows[i - 1]["ms"] <= 375)
        ):
            raise Uncertain("broken_trace")
        power, steer, cmd = (row.get(k) for k in ("power", "steer", "cmd"))
        if not (
            type(power) is int
            and -1 <= power <= 1
            and type(steer) is int
            and abs(steer) <= 100
            and type(cmd) is int
        ):
            raise Uncertain("invalid_controls")
        if i < 2 or i == len(rows) - 1:
            if power or steer or cmd != (PROBE if i < 2 else STOP):
                raise Uncertain("invalid_controls")
            if i < 2 and (type(row.get("v")) is not int or row["v"] != 0):
                raise Uncertain("invalid_controls")
        elif cmd != 1000 * power + steer:
            raise Uncertain("invalid_controls")
    last = rows[-1]
    if not (
        any(row["power"] == 1 for row in rows[2:-3])
        and last.get("road") == "stop"
        and type(last.get("v")) is int
        and 0 <= last["v"] <= 5
        and _number(last.get("turn"), -15, 15)
        and _number(last.get("s"), 0, original.length)
        and _number(last.get("yaw"), -180, 180)
        and _xy((last.get("x"), last.get("y")))
        and math.dist(original.at(last["s"]), (last["x"], last["y"])) <= 1.35
        and all(
            row.get("source") == "fit"
            and row.get("meter") == "ocr"
            and not row.get("broad")
            and not row.get("glyphs")
            and not row.get("facade")
            and _number(row.get("score"), 0.72, 1.001)
            and _number(row.get("fine"), 0.68, 1.001)
            and _number(row.get("dir"), -180, 180)
            and _xy((row.get("x"), row.get("y")))
            and _number(row.get("s"), 0, original.length)
            and type(row.get("v")) is int
            and 0 <= row["v"] <= 30
            for row in rows[-3:]
        )
        and any(
            row["power"] == -1
            and row.get("road") == "brake"
            and row.get("meter") == "ocr"
            and row.get("source") == "fit"
            and not row.get("glyphs")
            and last["ms"] - row["ms"] <= 650
            for row in rows[-8:-1]
        )
        and all(row["power"] <= 0 and abs(row["steer"]) <= 25 for row in rows[-3:])
        and all(abs(wrap(row["dir"] - last["dir"])) <= 6 for row in rows[-3:])
    ):
        raise Uncertain("unverified_approach")
    for a, b in zip(rows[-3:-1], rows[-2:]):
        dt = b["ms"] - a["ms"]
        displacement = (b["x"] - a["x"], b["y"] - a["y"])
        expected = dt * (a["v"] + b["v"]) / 7200
        forward, side = _relative(displacement, a["dir"])
        if not (
            60 <= dt <= 240
            and -1 <= a["v"] - b["v"] <= 10
            and -0.15 <= forward
            and abs(forward - expected) <= 0.40
            and abs(side) <= 0.22
            and abs(b["s"] - a["s"] - forward) <= 0.30
        ):
            raise Uncertain("discontinuous_approach")
    return original, last


def _relative(delta, heading):
    a = math.radians(heading)
    c, s = math.cos(a), math.sin(a)
    x, y = delta
    return x * c + y * s, y * c - x * s


def _position(course, last, p):
    start = last["s"]
    forward, side = _relative((p.xy[0] - last["x"], p.xy[1] - last["y"]), last["dir"])
    if not (
        -0.20 <= forward <= 1.25 and abs(side) <= 0.40 and abs(wrap(p.heading - last["dir"])) <= 6
    ):
        raise Uncertain("displaced_view")
    pr = course.project(p.xy, start, 2.0)
    if (
        pr.lateral > 1.3
        or not -0.3 <= pr.along - start <= 1.4
        or course.length - pr.along < 14
        or abs(aim(p.xy, course.at(pr.along + 4), p.heading)) > 21
    ):
        raise Uncertain("outside_view")
    origin, target = course.at(pr.along), course.at(pr.along + 4)
    if any(
        math.dist(course.at(pr.along + 4 * u), origin + u * (target - origin)) > 0.38
        for u in (0.25, 0.5, 0.75)
    ):
        raise Uncertain("corner_cut")
    # Another nearby station on a crossing or return leg is not a unique fix.
    t = np.clip(((p.xy - course.start) * course.delta).sum(1) / course.lengths**2, 0, 1)
    nearby = np.linalg.norm(course.start + t[:, None] * course.delta - p.xy, axis=1)
    along = course.s[:-1] + t * course.lengths
    if np.any((nearby <= pr.lateral + 1.5) & (abs(along - pr.along) > 12)):
        raise Uncertain("ambiguous_view")


def _binding(course, last, report, highway):
    if not (
        type(highway) in (tuple, list)
        and all(type(pair) in (tuple, list) and len(pair) == 2 for pair in highway)
    ):
        raise Uncertain("highway_range")
    end = 0.0
    for a, b in highway:
        if not (_number(a, end, course.length) and _number(b, a + 75, course.length)):
            raise Uncertain("highway_range")
        end = b
    return (
        tuple(map(tuple, course.points.tolist())),
        tuple(map(tuple, highway)),
        tuple((row["ms"], row["cmd"]) for row in report["trace"]),
        tuple(last[k] for k in ("ms", "x", "y", "s", "dir", "yaw", "v", "turn", "score", "fine")),
        tuple(map(tuple, report["stationary_check"])),
    )


def plan_view(
    course, report, first, second, *, release_ms, now_ms, attempted, highway=()
) -> ViewPlan:
    """Propose one small camera pan only when the verified rest is off axis.

    release_ms is the host capture barrier at completion of this trial's
    release and stationarity checks. Atomically claim the attempt before use.
    """
    if attempted is not False:
        raise Uncertain("view_attempted")
    course, last = _released(report, course)
    binding = _binding(course, last, report, highway)
    _pair(first, second, barrier=release_ms, now=now_ms)
    if first.rest.ms - release_ms > 1100 or now_ms - release_ms > 2400:
        raise Uncertain("stale_view")
    for p in (first.rest, second.rest):
        _position(course, last, p)
        skew = wrap(p.heading - p.yaw)
        if not 13 <= abs(skew) <= 35 or abs(wrap(p.yaw - last["yaw"])) > 8:
            raise Uncertain("view_range")
    dx = round(-wrap(mini_angle(_check_fix(second)) - 90) / 0.292)
    return ViewPlan(dx, now_ms, release_ms, (first, second), binding)


def confirm_view(
    course, report, plan, first, second, *, applied, started_ms, ended_ms, now_ms, highway=()
) -> Rejoin:
    """Check one completed gesture and two fresh observations, then use ordinary rejoin."""
    if not (
        type(plan) is ViewPlan
        and type(plan.before) is tuple
        and len(plan.before) == 2
        and type(plan.dx) is int
        and _stamp(plan.release_ms, plan.issued_ms, started_ms, ended_ms, now_ms)
        and type(applied) is tuple
        and len(applied) == 5
        and all(type(v) is int for v in applied)
        and applied == plan.swipe
        and 0 <= started_ms - plan.issued_ms <= 250
        and 210 <= ended_ms - started_ms <= 520
        and now_ms - plan.release_ms <= 5500
    ):
        raise Uncertain("invalid_view_gesture")
    if plan != plan_view(
        course,
        report,
        *plan.before,
        release_ms=plan.release_ms,
        now_ms=plan.issued_ms,
        attempted=False,
        highway=highway,
    ):
        raise Uncertain("changed_view_plan")
    _pair(first, second, barrier=ended_ms, now=now_ms)
    before = plan.before[1]
    if (
        first.capture_seq <= before.capture_seq
        or not plan.settle_ms <= first.rest.ms - ended_ms <= 1700
    ):
        raise Uncertain("stale_view")
    original, last = _released(report, course)
    expected = plan.dx * 0.292
    for p in (first.rest, second.rest):
        _position(original, last, p)
        if abs(wrap(p.heading - p.yaw)) > 8 or any(
            math.dist(q.rest.xy, p.xy) > 0.28
            or abs(wrap(p.heading - q.rest.heading)) > 3
            or abs(wrap(q.rest.yaw - p.yaw - expected)) > 7
            for q in plan.before
        ):
            raise Uncertain("view_drift")
    rotation = wrap(before.rest.yaw - first.rest.yaw)
    fit = register(_check_fix(before), _check_fix(first), rotation, 12)
    if not (
        fit.score >= 0.62
        and abs(wrap(fit.angle - rotation)) <= 1.5
        and math.hypot(*fit.translation) <= 0.75
    ):
        raise Uncertain("unconfirmed_turn")
    return rejoin(
        original,
        last,
        first.rest,
        second.rest,
        highway=highway,
        coast_history=report["stationary_check"],
    )
