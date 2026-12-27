"""Observe rental placement on screen before engaging the scooter.

The rental dialog, a transient nonzero dial, and the final parking spot can
appear in consecutive frames. Never drive through a placement animation.
Timestamps are monotonic seconds from the same clock as the confirmation tap.
"""

from __future__ import annotations

import math

from .black_russia_radar import Uncertain, wrap
from .black_russia_vehicle import bearing
from .black_russia_yard_start import Yard


class Placement:
    """One rental, a finite survey, two independent stationary views and a hard cut-off."""

    def __init__(self, yard: Yard, plans, paid_at: float):
        keys = frozenset(plans)
        if not math.isfinite(paid_at) or not keys or keys != {s.key for s in yard.slots}:
            raise Uncertain("unprepared_departure")
        self.yard = yard
        self.paid_at = paid_at
        self.last = paid_at
        self._reference = None
        self._closed = False

    def _abort(self, reason):
        self._closed = True
        self._reference = None
        raise Uncertain(reason)

    def observe(self, at, *, pedals, throttle, empty, speed, pose=None):
        """Return the chosen key and pose only once. Never issue an input."""
        if self._closed:
            raise Uncertain("placement_closed")
        if not math.isfinite(at) or at <= self.last or at - self.paid_at > 11.3:
            self._abort("placement_time")
        self.last = at
        if throttle is not False or empty is not False:
            self._abort("placement_controls")
        if pedals is not True or speed is None:
            self._reference = None
            return None
        if type(speed) not in (int, float) or not 0 <= speed <= 99:
            self._abort("placement_speed")
        if speed != 0:
            self._reference = None
            if speed > 8 or at - self.paid_at > 4.5:
                self._abort("placement_moving")
            return None
        if pose is None:
            self._reference = None
            return None
        try:
            slot = self.yard.choose(pose)
        except Uncertain:
            self._reference = None
            raise
        prior = self._reference
        self._reference = (at, slot, pose)
        if prior is None or at - prior[0] > 1.45:
            return None
        then, expected, first = prior
        if at - then < 0.08:
            self._reference = (then, expected, first)
            return None
        if (
            slot != expected
            or math.dist(first.xy, pose.xy) > 0.25
            or abs(wrap(bearing(first) - bearing(pose))) > 2.65
        ):
            self._abort("placement_shift")
        try:
            self.yard.verify(first, pose, expected)
        except Uncertain:
            self._closed = True
            raise
        self._closed = True
        return slot, pose
