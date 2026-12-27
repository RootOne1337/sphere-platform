"""One bounded camera adjustment between stopped game scooter observations.

A plan is a screen gesture, never permission to move. Only a new pair of
measurements after the gesture can pass rejoin. All yaw angles are in degrees.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .black_russia_radar import Uncertain, wrap
from .black_russia_rejoin import AtRest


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


def plan_pan(first, second, *, last, history, trial_state, gas_state):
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
    return Pan(second, round(skew / 0.292))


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
