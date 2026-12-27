"""Shadow-only second-frame review of a first scooter obstacle brake.

A result can never authorize power, release an alert or certify clearance.
All times are monotonic milliseconds from the same observation clock.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from .black_russia_clearance import ObjectBox
from .black_russia_radar import wrap


@dataclass(frozen=True, slots=True)
class DistantFrame:
    """One native 1920 x 1080 observation, before any braking decision.

    Supply every detection except independently verified self detections.
    trusted requires a complete, unobstructed view, primary speed, local pose,
    actual target turn and healthy independent guards. Unknowns veto a coast.
    """

    seq: int
    ms: int
    speed_kmh: int | None
    yaw: float
    heading: float
    turn: float
    boxes: tuple[ObjectBox, ...]
    trusted: bool
    crossing: bool


@dataclass(frozen=True, slots=True)
class DistantDecision:
    mode: Literal["brake", "coast"]
    reason: str
    until_ms: int | None = None  # exclusive, or the next frame if earlier


def _integer(value):
    return type(value) is int and value >= 0


def _angle(value):
    return type(value) in (float, int) and -180 <= value <= 180


def _small_car(box):
    if not (
        isinstance(box, ObjectBox)
        and type(box.label) is int
        and box.label == 2
        and type(box.score) in (float, int)
        and 0.65 <= box.score <= 1
        and all(_integer(v) for v in (box.left, box.top, box.right, box.bottom))
        and 416 < box.left < box.right < 1504
        and 487 <= box.bottom <= 520
    ):
        return False
    w, h = box.right - box.left, box.bottom - box.top
    return 20 <= w <= 52 and 14 <= h <= 32 and 1.1 * h <= w <= 2.4 * h


def _shrinking(a, b):
    w, h = a.right - a.left, a.bottom - a.top
    u, v = b.right - b.left, b.bottom - b.top
    overlap = max(0, min(a.right, b.right) - max(a.left, b.left)) * max(
        0, min(a.bottom, b.bottom) - max(a.top, b.top)
    )
    return (
        0 <= w - u <= 4
        and 0 <= h - v <= 4
        and max(w - u, h - v) >= 2
        and 0 <= a.bottom - b.bottom <= 4
        and abs(a.left + a.right - b.left - b.right) <= 24
        and 3 * overlap >= w * h + u * v  # IoU >= 0.5
    )


def _ray(pixels):
    # Sensitivity case beyond the local 1061..1177 px focal fits.
    return math.degrees(math.atan2(pixels, 1200))


def _opening(first, second, skew, next_skew):
    a, b = first.boxes[0], second.boxes[0]
    side = 1 if a.left > 960 else -1
    yaw_delta = wrap(second.yaw - first.yaw)
    turn_delta = second.turn - first.turn
    if (
        abs(yaw_delta) > 0.5
        or abs(wrap(second.heading - first.heading)) > 0.5
        or abs(turn_delta) > 1
        or not 0 <= side * first.turn <= 3
        or not 0 <= side * second.turn <= 3
    ):
        return False

    def edges(box):
        return (box.left - 960, box.right - 960) if side > 0 else (960 - box.right, 960 - box.left)

    old, new = edges(a), edges(b)
    # Cover the optical axis, current course and requested course, including
    # their sweep between the observations. Positive turn means screen left.
    axis = max(
        0,
        side * skew,
        side * next_skew,
        side * (skew - first.turn),
        side * (next_skew - second.turn),
    )
    if _ray(min(old[0], new[0]) - 6) < axis + 2:
        return False
    # Both edges must open despite +/-2 px per endpoint and camera motion.
    drift = max(
        0, side * yaw_delta, side * (next_skew - skew), side * (next_skew - skew - turn_delta)
    )
    return all(_ray(q - 2) - _ray(p + 2) > drift for p, q in zip(old, new))


def distant_vehicle(
    alert_frames: tuple[DistantFrame, ...],
    *,
    first_alert_ms: int,
    now_ms: int,
    gas_released: bool,
    same_track: bool,
) -> DistantDecision:
    """Review only the first would-be brake after an initial neutral alert.

    Supply the whole episode from the immutable first alert, never a sliding
    pair. Require independent confirmation of neutral throttle and association.
    An existing brake or stop always takes precedence. No state or timer is
    installed here. The next frame or the deadline ends the suggestion.
    """
    if gas_released is not True or same_track is not True:
        return DistantDecision("brake", "unverified")
    if (
        not isinstance(alert_frames, tuple)
        or len(alert_frames) != 2
        or not all(isinstance(r, DistantFrame) for r in alert_frames)
    ):
        return DistantDecision("brake", "episode")
    first, second = alert_frames
    if (
        not all(
            _integer(v)
            for v in (first_alert_ms, now_ms, first.ms, second.ms, first.seq, second.seq)
        )
        or first_alert_ms != first.ms
        or second.seq != first.seq + 1
        or not 80 <= second.ms - first.ms <= 165
        or not 0 <= now_ms - second.ms <= 60
        or now_ms >= first_alert_ms + 300
    ):
        return DistantDecision("brake", "clock")
    for frame in alert_frames:
        if (
            frame.trusted is not True
            or frame.crossing is not False
            or not _integer(frame.speed_kmh)
            or not 8 <= frame.speed_kmh <= 24
            or not all(_angle(v) for v in (frame.yaw, frame.heading, frame.turn))
        ):
            return DistantDecision("brake", "observation")
        if (
            not isinstance(frame.boxes, tuple)
            or len(frame.boxes) != 1
            or not _small_car(frame.boxes[0])
        ):
            return DistantDecision("brake", "scene")
    skew, next_skew = (wrap(f.yaw - f.heading) for f in alert_frames)
    a, b = first.boxes[0], second.boxes[0]
    if (
        max(abs(skew), abs(next_skew)) > 5
        or not -2 <= second.speed_kmh - first.speed_kmh <= 1
        or not a.risk(skew)
        or not b.risk(next_skew)
    ):
        return DistantDecision("brake", "context")
    if not _shrinking(a, b) or not _opening(first, second, skew, next_skew):
        return DistantDecision("brake", "geometry")
    return DistantDecision("coast", "outward", min(first_alert_ms + 300, second.ms + 165))
