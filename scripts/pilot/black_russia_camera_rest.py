"""One bounded camera correction on a released, stationary scooter.

Never make a driving decision here. A newly aligned view needs a new road
observation, route check and the ordinary stationary rejoin or arc planner.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real

from .black_russia_radar import Uncertain, wrap
from .black_russia_rejoin import AtRest


@dataclass(frozen=True)
class CameraTurn:
    origin: AtRest
    pixels: int


def _good(p):
    return (
        isinstance(p, AtRest)
        and type(p.ms) is int
        and p.ms >= 0
        and type(p.speed) is int
        and p.speed == 0
        and p.idle is True
        and isinstance(p.xy, (tuple, list))
        and len(p.xy) == 2
        and all(
            isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v)
            for v in (*p.xy, p.yaw, p.heading, p.score, p.detail)
        )
        and max(abs(v) for v in p.xy) <= 3500
        and max(abs(p.yaw), abs(p.heading)) <= 180
        and 0.69 <= p.score <= 1.001
        and 0.65 <= p.detail <= 1.001
    )


def _pair(a, b, now_ms):
    if not (
        _good(a)
        and _good(b)
        and type(now_ms) is int
        and 75 <= b.ms - a.ms <= 1250
        and 0 <= now_ms - b.ms <= 390
    ):
        raise Uncertain("camera_rest")
    if (
        math.dist(a.xy, b.xy) > 0.32
        or abs(wrap(b.yaw - a.yaw)) > 1.8
        or abs(wrap(b.heading - a.heading)) > 3.0
        or abs(wrap((b.heading - b.yaw) - (a.heading - a.yaw))) > 2.5
    ):
        raise Uncertain("camera_motion")


def camera_turn(
    a: AtRest, b: AtRest, *, now_ms: int, released: bool, healthy: bool, attempted: bool
):
    """Plan a single view change from a fresh, same-session native frame pair.

    Swipe scale is calibrated on the 1920 x 1080 LDPlayer game surface. Idle
    means the unoccluded vehicle HUD, both pedals up, zero read directly. The
    caller must preserve the release and foreground guard during the change.
    """
    if released is not True or healthy is not True or attempted is not False:
        raise Uncertain("camera_guard")
    _pair(a, b, now_ms)
    d1, d2 = wrap(a.heading - a.yaw), wrap(b.heading - b.yaw)
    if max(abs(d1), abs(d2)) <= 11:
        return None
    if not (11 < abs(d1) <= 40 and 11 < abs(d2) <= 40 and d1 * d2 > 0):
        raise Uncertain("camera_range")
    return CameraTurn(b, round(-(d1 + d2) / 0.584))


def verify_turn(turn: CameraTurn, a: AtRest, b: AtRest, *, now_ms: int, healthy: bool):
    """Return a refined rest observation, never route or throttle permission."""
    if healthy is not True or not isinstance(turn, CameraTurn) or not _good(turn.origin):
        raise Uncertain("camera_guard")
    _pair(a, b, now_ms)
    p = turn.origin
    if not (
        type(turn.pixels) is int
        and 37 <= abs(turn.pixels) <= 137
        and 220 <= a.ms - p.ms <= 2600
        and b.ms - p.ms <= 3600
    ):
        raise Uncertain("camera_epoch")
    for q in (a, b):
        moved = wrap(q.yaw - p.yaw)
        if (
            math.dist(q.xy, p.xy) > 0.42
            or abs(wrap(q.heading - p.heading)) > 4.5
            or abs(wrap(q.heading - q.yaw)) > 8
            or moved * turn.pixels >= 0
            or abs(moved + turn.pixels * 0.292) > 8
        ):
            raise Uncertain("camera_change")
    return b
