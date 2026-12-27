"""Select a preflighted turn from fresh, stationary views of a rental yard.

This module never pays for a rental or sends input.  A cabinet location and a
vehicle slot are different poses.  Match every surveyed row before falling back
to a whole-map fix.  A failed local hypothesis cannot veto a different row.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .black_russia_evening import stopped_fit
from .black_russia_radar import Uncertain, wrap
from .black_russia_vehicle import bearing


@dataclass(frozen=True)
class Slot:
    key: int
    xy: tuple[float, float]
    heading: float
    yaw: float

    def __post_init__(self):
        if (
            type(self.key) is not int
            or len(self.xy) != 2
            or not all(math.isfinite(x) for x in (*self.xy, self.heading, self.yaw))
            or abs(wrap(self.heading - self.yaw)) > 8
        ):
            raise Uncertain("invalid_slot")


def _credible(p):
    return (
        not getattr(p, "broad", False)
        and len(p.xy) == 2
        and all(math.isfinite(v) for v in (*p.xy, p.arrow, p.yaw))
        and 0.665 <= p.luma <= 1.001
        and 0.62 <= p.detail <= 1.001
        and abs(wrap(bearing(p) - p.yaw)) <= 8
    )


def _same_view(a, b):
    return (
        math.dist(a.xy, b.xy) <= 0.48
        and abs(wrap(a.yaw - b.yaw)) <= 1.5
        and abs(wrap(bearing(a) - bearing(b))) <= 3
    )


@dataclass(frozen=True)
class Yard:
    slots: tuple[Slot, ...]
    seeds: tuple[int, ...]

    def __post_init__(self):
        keys = {v.key for v in self.slots}
        if (
            not self.slots
            or len(keys) != len(self.slots)
            or not self.seeds
            or len(set(self.seeds)) != len(self.seeds)
            or not set(self.seeds) <= keys
        ):
            raise Uncertain("invalid_yard")
        # Every known slot needs a local lookup. Never punt a whole row to global search.
        points = [s for s in self.slots if s.key in self.seeds]
        for s in self.slots:
            if not any(
                math.dist(s.xy, q.xy) <= 5.0 and abs(wrap(s.yaw - q.yaw)) < 2.6 for q in points
            ):
                raise Uncertain("uncovered_slot")

    def choose(self, p):
        if not _credible(p):
            raise Uncertain("unverified_parking_view")
        matches = [
            (math.dist(p.xy, v.xy), v.key)
            for v in self.slots
            if abs(wrap(bearing(p) - v.heading)) < 2.6 and abs(wrap(p.yaw - v.yaw)) < 3.0
        ]
        if not matches or min(matches)[0] > 0.39:
            raise Uncertain("unseen_slot")
        return min(matches)[1]

    def locate(self, roi, raster, *, cold=None, fit=stopped_fit):
        poses = []
        for slot in self.slots:
            if slot.key not in self.seeds:
                continue
            try:
                p = fit(roi, raster, slot.xy, slot.yaw)
                self.choose(p)
            except Uncertain:
                continue
            poses.append(p)
        if not poses:
            if cold is None:
                raise Uncertain("yard_unresolved")
            p = cold()
            self.choose(p)
            return p
        for i, p in enumerate(poses):
            if any(not _same_view(p, b) for b in poses[:i]):
                raise Uncertain("conflicting_slots")
        return max(poses, key=lambda q: q.luma + q.detail)

    def verify(self, first, second, expected):
        """Recheck the chosen departure after the game finishes placing the rider."""
        if (
            self.choose(first) != expected
            or self.choose(second) != expected
            or not _same_view(first, second)
        ):
            raise Uncertain("slot_changed")
        return second
