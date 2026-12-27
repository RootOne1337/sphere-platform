"""Resume a surveyed pedestrian course after a short isolated loss of radar.

The caller supplies a foreground Session, a reviewed pedestrian Course and a
confirmed anchor. The input driver always releases the old contact first.
Rejoining requires two new stationary observations and a separate driver
start check. No course planning, job choice, map input or background loop.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np

from .black_russia_course import Course
from .black_russia_field import Pose, register
from .black_russia_health import arc_fraction
from .black_russia_pedals import pedals
from .black_russia_radar import Uncertain, tile, wrap
from .black_russia_stride import Anchor, trial
from .black_russia_walk import aim


@dataclass(frozen=True)
class Resume:
    anchor: Anchor
    rest: tuple[tuple[float, float], ...]
    forward: float
    lateral: float


def _finite(*args):
    return all(
        isinstance(z, (int, float, np.integer, np.floating))
        and not isinstance(z, bool)
        and math.isfinite(z)
        for z in args
    )


def _last(report):
    if (
        not isinstance(report, dict)
        or report.get("status") != "lost_radar"
        or report.get("blocking_panel") is not None
        or not isinstance(report.get("test"), dict)
        or report["test"].get("trial_state") != "released"
    ):
        raise Uncertain("unreleased_or_different_stop")
    rows = report.get("trace")
    missing = report.get("missing")
    scene = report.get("scene")
    if (
        not isinstance(rows, list)
        or len(rows) < 5
        or not isinstance(missing, list)
        or not missing
        or not isinstance(scene, list)
    ):
        raise Uncertain("walk_history")
    for row in rows[-3:]:
        if (
            not isinstance(row, dict)
            or row.get("source") not in (None, "fit")
            or not _finite(
                *(
                    row.get(k)
                    for k in ("ms", "x", "y", "yaw", "s", "off", "fine", "score", "seq", "cmd")
                )
            )
            or type(row["seq"]) is not int
            or type(row["ms"]) is not int
            or not 0 <= row["off"] <= 1.05
            or not 0 < row["score"] <= 1.001
            or not 0 < row["fine"] <= 1.001
            or row["s"] < 0
            or abs(row["cmd"]) > 1800
        ):
            raise Uncertain("walk_history")
    end = rows[-1]
    if (
        end["s"] < 1.6
        or end["ms"] < 1
        or end["seq"] < 4
        or not any(row["score"] >= 0.65 and row["fine"] >= 0.62 for row in rows[-3:])
    ):
        raise Uncertain("walk_confidence")
    for prev, row in zip(rows[-3:-1], rows[-2:]):
        dt = row["ms"] - prev["ms"]
        if (
            not 0 < dt <= 480
            or not 1 <= row["seq"] - prev["seq"] <= 2
            or not -0.24 <= row["s"] - prev["s"] <= 1.1 + dt * 0.0059
            or abs(wrap(row["yaw"] - prev["yaw"])) > 5.5
        ):
            raise Uncertain("walk_momentum")
    if end["s"] - rows[-3]["s"] < 0.4:
        raise Uncertain("walk_blocked")
    prev = end
    for failure in missing:
        if not (
            isinstance(failure, (tuple, list))
            and len(failure) == 3
            and type(failure[0]) is int
            and type(failure[1]) is int
        ):
            raise Uncertain("walk_gap")
        if failure[0] <= end["seq"]:
            continue
        if not (
            failure[0] == prev["seq"] + 1
            and failure[1] > prev["ms"]
            and failure[2] in ("weak_registration", "too_little_map", "little_detail")
        ):
            raise Uncertain("walk_gap")
        prev = {"seq": failure[0], "ms": failure[1]}
    if not (1 <= prev["seq"] - end["seq"] <= 2 and 0 < prev["ms"] - end["ms"] <= 480):
        raise Uncertain("walk_gap")
    if any(
        not isinstance(q, (list, tuple))
        or len(q) != 3
        or not _finite(*q)
        or q[1] >= end["ms"] - 520
        for q in scene
    ):
        raise Uncertain("walk_threat")
    return end


def _point(row):
    return (row["x"], row["y"])


def _pose(p):
    if (
        not isinstance(p, Pose)
        or np.shape(p.xy) != (2,)
        or not _finite(*p.xy, p.yaw, p.arrow, p.luma, p.detail)
        or p.broad
        or not 0.675 <= p.luma <= 1.001
        or not 0.655 <= p.detail <= 1.001
    ):
        raise Uncertain("weak_walk_settle")


def rejoin(report, course, one, two):
    """Choose one suffix near the last measurement. Never jump to a later branch."""
    end = _last(report)
    _pose(one)
    _pose(two)
    if (
        math.dist(one.xy, two.xy) > 0.46
        or abs(wrap(one.yaw - two.yaw)) > 1.1
        or abs(wrap(one.arrow - two.arrow)) > 3
    ):
        raise Uncertain("moving_settle")
    if (
        not isinstance(course, Course)
        or end["s"] >= course.length
        or math.dist(_point(end), course.at(end["s"])) > end["off"] + 0.07
    ):
        raise Uncertain("old_route")
    for p in (one, two):
        if math.dist(_point(end), p.xy) > 4.4 or abs(wrap(end["yaw"] - p.yaw)) > 9:
            raise Uncertain("shift_after_release")
        pr = course.project(p.xy, end["s"], 4.6)
        if pr.lateral > 0.78 or pr.along < end["s"] - 0.12 or course.length - pr.along < 4.4:
            raise Uncertain("no_rejoin_room")
        if abs(aim(p.xy, course.at(pr.along + 5), p.yaw)) > 12:
            raise Uncertain("new_turn")
    # Keep every corner and the old endpoint. Starting on the planned axis
    # rather than on the measured centre avoids a shortcut through a corner.
    pts = [course.at(pr.along), *course.points[course.s > pr.along + 1e-4]]
    rest = Course(pts)
    return Resume(
        Anchor(two.xy, two.yaw),
        tuple(tuple(map(float, x)) for x in rest.points),
        pr.along,
        pr.lateral,
    )


def confirm(session, report, course, *, clock=time.monotonic, pause=time.sleep):
    """Local remeasurement from two guarded native frames after a verified release."""
    end = _last(report)
    t0 = clock()
    pause(0.49)
    pair = []
    for _ in range(2):
        f = session.hud()
        if pedals(f) or (arc_fraction(f) or 0.0) < 0.24:
            raise Uncertain("walk_hud_changed")
        p = register(tile(f), session.atlas.raster, _point(end), end["yaw"], acquire=True)
        _pose(p)
        pair.append(p)
    if not 0 < clock() - t0 <= 4.2:
        raise Uncertain("walk_expired")
    return rejoin(report, course, *pair)


def follow(
    session,
    adb,
    serial,
    route,
    *,
    anchor,
    execute=False,
    limit=110,
    arrival=None,
    rejoins=2,
    clock=time.monotonic,
):
    """One explicitly requested course with at most two short local restarts.

    Every restart uses the original driver with its two startup observations.
    A raw stop remains in legs even if an endpoint is subsequently verified.
    """
    if (
        type(execute) is not bool
        or type(limit) not in (int, float)
        or not 1 <= limit <= 125
        or type(rejoins) is not int
        or not 0 <= rejoins <= 2
        or not isinstance(anchor, Anchor)
    ):
        raise ValueError("walk_settings")
    course = Course(route)
    start = clock()
    legs = []
    transitions = []
    refusal = None
    for attempt in range(rejoins + 1):
        left = limit - (clock() - start)
        if not 0 < left <= limit or attempt and left < 4:
            if not legs:
                raise Uncertain("walk_budget")
            refusal = "walk_budget"
            break
        try:
            report = trial(
                session,
                adb,
                serial,
                course.points,
                execute=execute,
                anchor=anchor,
                limit=left,
                arrival=arrival,
            )
        except Uncertain as exc:
            if not legs:
                raise
            # A changed HUD can veto the second launch. Preserve the earlier
            # release and the reason. Never retry a failed preflight.
            refusal = str(exc)
            break
        legs.append(dict(report, route=course.points.tolist()))
        if not execute or report["status"] != "lost_radar" or attempt == rejoins:
            break
        t = clock()
        if not _finite(t) or t - start + 5 > limit or t < start:
            refusal = "walk_budget"
            break
        try:
            next_leg = confirm(session, report, course)
        except Uncertain as exc:
            refusal = str(exc)
            break
        seconds = clock() - t
        if not 0 < seconds <= 4.2:
            refusal = "walk_expired"
            break
        anchor = next_leg.anchor
        course = Course(next_leg.rest)
        transitions.append(
            dict(
                seconds=round(seconds, 3),
                forward=round(next_leg.forward, 3),
                lateral=round(next_leg.lateral, 3),
                xy=list(anchor.xy),
            )
        )
    duration = clock() - start
    if not _finite(duration) or duration < 0:
        duration = None
        refusal = "walk_clock"
    return dict(
        status=legs[-1]["status"],
        legs=legs,
        transitions=transitions,
        refusal=refusal,
        seconds=round(duration, 3) if duration is not None else None,
    )
