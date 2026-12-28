"""One bounded camera adjustment between stopped game scooter observations.

A plan is a screen gesture, never permission to move. Only a new pair of
measurements after the gesture can pass rejoin. All yaw angles are in degrees.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .black_russia_radar import Uncertain, wrap
from .black_russia_rejoin import AtRest
from .black_russia_walk import aim


@dataclass(frozen=True)
class Pan:
    reference: AtRest
    dx: int


def _pair(a, b):
    for p in (a, b):
        if not (
            p.idle is True
            and type(p.speed) is int
            and p.speed == 0
            and len(p.xy) == 2
            and all(math.isfinite(z) for z in (*p.xy, p.ms, p.yaw, p.heading))
            and 0.67 <= p.score <= 1.001
            and 0.62 <= p.detail <= 1.001
        ):
            raise Uncertain("pan_unverified")
    if not (
        85 <= b.ms - a.ms <= 1650
        and math.dist(a.xy, b.xy) <= 0.33
        and abs(wrap(b.heading - a.heading)) <= 3.5
        and abs(wrap(b.yaw - a.yaw)) <= 2.4
    ):
        raise Uncertain("pan_unstable")


def _preview(course, last, second, skew):
    """Aim slightly into a verified low-speed bend, never away from travel."""
    if course is None or not (
        last.get("road") == "stop"
        and last["v"] <= 4
        and 16 <= abs(skew) <= 50
        and math.dist(second.xy, (last["x"], last["y"])) <= 0.75
        and abs(wrap(second.heading - last["dir"])) <= 5
        and second.score >= 0.72
        and second.detail >= 0.68
    ):
        return 0.0
    if not isinstance(last.get("s"), (float, int)) or not 0 <= last["s"] <= course.length:
        raise Uncertain("pan_station")
    pr = course.project(second.xy, last["s"], 7.0)
    if abs(pr.along - last["s"]) > 0.80 or pr.lateral > 0.35 or course.length - pr.along < 11:
        return 0.0
    near, far = (aim(second.xy, course.at(pr.along + d), second.heading) for d in (2.0, 5.0))
    if not (near * skew < 0 and near * far > 0 and 8 <= abs(near) <= 32 and 15 <= abs(far) <= 38):
        return 0.0
    return math.copysign(min(7.0, abs(near) * 0.48), near)


def plan_pan(first, second, *, last, history, trial_state, gas_state, course=None):
    """Report None when the stopped pair already faces the lane."""
    if (
        trial_state != "released"
        or gas_state != "off"
        or len(history) < 3
        or any(
            len(z) != 4
            or type(z[1]) is not int
            or z[1] != 0
            or z[2] is not False
            or z[3] is not True
            for z in history[-3:]
        )
    ):
        raise Uncertain("pan_release")
    _pair(first, second)
    if not (
        last.get("source") == "fit"
        and last.get("meter") == "ocr"
        and last.get("v") is not None
        and 0 <= last["v"] <= 24
        and math.dist((last["x"], last["y"]), second.xy) <= 3.2
        and abs(wrap(last["dir"] - second.heading)) <= 12.0
        and abs(wrap(last["yaw"] - second.yaw)) <= 12.0
    ):
        raise Uncertain("pan_displaced")
    skew = wrap(second.yaw - second.heading)
    if max(abs(skew), abs(wrap(first.yaw - first.heading))) <= 10.5:
        return None
    if not 10 <= abs(skew) <= 72 or abs(wrap(first.yaw - first.heading - skew)) > 4.0:
        raise Uncertain("pan_angle")
    lead = _preview(course, last, second, skew)
    return Pan(second, round((skew - lead) / 0.292))


def verify_pan(plan, first, second):
    """A moving scooter, an old frame or an unsettled camera invalidates the plan."""
    _pair(first, second)
    ref = plan.reference
    if not (200 <= first.ms - ref.ms and second.ms - ref.ms <= 5300):
        raise Uncertain("pan_stale")
    for p in (first, second):
        if not (
            math.dist(ref.xy, p.xy) <= 0.43
            and abs(wrap(ref.heading - p.heading)) <= 4.5
            and abs(wrap(p.heading - p.yaw)) <= 10.5
            and abs(wrap(p.yaw - ref.yaw)) >= 5.0
        ):
            raise Uncertain("pan_failed")
