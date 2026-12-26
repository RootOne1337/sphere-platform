"""Passive review of vehicle motion in a short, consecutive scooter view.

No result of this module clears a lane or releases a latched obstacle. Supply
unfiltered detections from the original 1920 x 1080 road view, excluding the
known rider. The input must be from one camera, shot and session. No history
is retained, and the most recent sample is the end of the observation window.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from .black_russia_clearance import ObjectBox
from .black_russia_radar import wrap

_VEHICLES = (2, 5, 7)


@dataclass(frozen=True)
class SideFrame:
    ms: int
    boxes: tuple[ObjectBox, ...]
    yaw: float
    heading: float
    turn: float
    speed: float | None  # Only the primary speed. Missing or secondary is None.
    trusted: bool  # Current lease, focus, camera, verified fit and credible route.
    crossing: bool
    latched: bool  # State before this sample, including stationary confirmation.


@dataclass(frozen=True)
class SideEvidence:
    motion: Literal["unknown", "crossing", "closing", "opening", "receding"] = "unknown"
    side: int = 0  # Screen direction, -1 left, +1 right.
    review: bool = False  # Candidate false alarm for offline review only.


def _number(x):
    return type(x) is int or (type(x) is float and math.isfinite(x))


def _valid(p):
    return (
        isinstance(p, SideFrame)
        and type(p.ms) is int
        and p.ms >= 0
        and p.trusted is True
        and type(p.crossing) is bool
        and type(p.latched) is bool
        and all(_number(a) and abs(a) <= 180 for a in (p.yaw, p.heading, p.turn))
        and (p.speed is None or _number(p.speed) and 0 <= p.speed <= 160)
        and isinstance(p.boxes, tuple)
        and len(p.boxes) <= 24
        and all(
            isinstance(b, ObjectBox)
            and type(b.label) is int
            and _number(b.score)
            and 0 <= b.score <= 1
            and all(type(z) is int for z in (b.left, b.top, b.right, b.bottom))
            and 0 <= b.left < b.right <= 1920
            and 0 <= b.top < b.bottom <= 1080
            for b in p.boxes
        )
    )


def _vehicles(p):
    # The detector can report bus and truck scores for exactly the same
    # rectangle. Never combine boxes by proximity or merge a person into a car.
    found = {}
    for b in p.boxes:
        if b.label in _VEHICLES:
            key = b.left, b.top, b.right, b.bottom
            if key not in found or b.score > found[key].score:
                found[key] = b
    return tuple(found.values())


def _width(b):
    return b.right - b.left


def _gap(b):
    return max(0, b.left - 960, 960 - b.right)


def _overlap(a, b):
    return min(a.right, b.right) - max(a.left, b.left) >= 0.4 * min(_width(a), _width(b))


def _closing(groups):
    # An additional warning, even in crowds. Only associate a unique
    # predecessor twice. Never rely on one large estimated displacement.
    def previous(group, b):
        matches = [a for a in group if _overlap(a, b)]
        if len(matches) == 1:
            a = matches[0]
            if (
                a.score >= 0.45
                and a.bottom + 4 <= b.bottom
                and _width(a) * 1.08 <= _width(b)
                and abs(a.top - b.top) <= 24
            ):
                return a
        return None

    for c in groups[-1]:
        if c.score < 0.45 or c.bottom < 455 or _gap(c) > 125:
            continue
        b = previous(groups[-2], c)
        a = previous(groups[-3], b) if b else None
        if not a or c.bottom - a.bottom < 13 or _width(c) < 1.30 * _width(a):
            continue
        if max(map(_gap, (a, b, c))) <= 32 or (_gap(a) >= _gap(b) + 8 and _gap(b) >= _gap(c) + 12):
            return True
    return False


def _margin(b, angle, side):
    # Stress the local flat-road estimate against a smaller depth scale,
    # larger focal length and camera standoff. Only use the correction when
    # the scooter points away. This heuristic does not bound detector errors.
    if not -6 <= angle * side <= -1.5:
        return 0.0
    depth = 1800 / (b.bottom + 2 - 411)
    a = math.radians(abs(angle) - 0.5)
    return (_gap(b) - 3) * depth / 1080 * math.cos(a) + (depth - 5.5) * math.sin(a)


def assess_side(frames: tuple[SideFrame, ...], *, now_ms: int) -> SideEvidence:
    """Inspect three or four successive inputs, newest last. Never skip a miss."""
    unknown = SideEvidence()
    if (
        not isinstance(frames, tuple)
        or len(frames) not in (3, 4)
        or type(now_ms) is not int
        or not all(_valid(p) for p in frames)
        or not 0 <= now_ms - frames[-1].ms <= 120
        or any(not 70 <= b.ms - a.ms <= 180 for a, b in zip(frames, frames[1:]))
    ):
        return unknown
    if any(p.crossing for p in frames):
        return SideEvidence("crossing")
    if any(abs(wrap(p.yaw - frames[0].yaw)) > 3 for p in frames):
        return unknown
    groups = tuple(_vehicles(p) for p in frames)
    if _closing(groups):
        return SideEvidence("closing")
    if len(frames) != 4 or any(len(group) != 1 for group in groups):
        return unknown
    if any(b.label not in _VEHICLES for p in frames for b in p.boxes):
        return unknown
    track = tuple(group[0] for group in groups)
    side = 1 if track[-1].left > 960 else -1
    angles = [wrap(p.yaw - p.heading) for p in frames]
    if (
        any(
            b.score < 0.36
            or b.left <= 424
            or b.right >= 1496
            or not 350 <= b.top <= 455
            or not 455 <= b.bottom <= 620
            or not 0.60 <= _width(b) / (b.bottom - b.top) <= 2.40
            or (b.left - 960 if side > 0 else 960 - b.right) < 12
            for b in track
        )
        or not track[-1].risk(angles[-1])
        or max(map(abs, angles)) > 8
        or max(angles) - min(angles) > 1
        or any(abs(wrap(p.yaw - frames[0].yaw)) > 1 for p in frames)
    ):
        return unknown
    pairs = tuple(zip(track, track[1:]))
    if any(not _overlap(a, b) or abs(a.top - b.top) > 25 for a, b in pairs):
        return unknown

    opening = all(
        _gap(b) >= _gap(a) + 10
        and b.bottom >= a.bottom + 6
        and _width(b) >= _width(a) + 8
        and _gap(b) / _width(b) >= _gap(a) / _width(a) + 0.05
        for a, b in pairs
    )
    ratio_change = abs(_gap(track[-1]) / _width(track[-1]) - _gap(track[0]) / _width(track[0]))
    receding = ratio_change <= 0.10 and all(
        b.bottom <= a.bottom - 10
        and _width(b) <= 0.82 * _width(a)
        and 0 < _gap(b) < _gap(a)
        and abs(_gap(b) / _width(b) - _gap(a) / _width(a)) <= 0.09
        for a, b in pairs
    )
    if not opening and not receding:
        return unknown
    margins = [_margin(b, angle, side) for b, angle in zip(track, angles)]
    speeds = [p.speed for p in frames if p.speed is not None and 8 <= p.speed <= 34]
    review = (
        not any(p.latched for p in frames)
        and len(speeds) == 4
        and max(speeds) - min(speeds) <= 6
        and min(b.score for b in track) >= 0.42
        and sum(b.score for b in track) >= 2.2
        and track[-1].score >= 0.65
        and all(5 <= p.turn * side <= 16 for p in frames)
        and track[-2].risk(angles[-2])
        and all(not b.risk(angle) for b, angle in zip(track[:2], angles[:2]))
        and min(margins) >= 1.0
        and margins[-2] >= 1.25
        and margins[-1] >= 1.50
        and (not opening or all(b > a for a, b in zip(margins, margins[1:])))
    )
    return SideEvidence("opening" if opening else "receding", side, review)
