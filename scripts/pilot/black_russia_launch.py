"""Short stationary traffic check for a reviewed scooter departure.

Coordinates are for the unscaled 1920 x 1080 HUD. A matched flank is on
the outside of the actual first turn. This evidence expires after a few
metres. A crossing box on the inside of the turn has priority.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np

from .black_russia_radar import wrap


@dataclass(frozen=True)
class DepartureView:
    visible: tuple
    outside: tuple = ()
    crossing: tuple = ()


class LaunchSight:
    def __init__(self, course):
        self.course = course
        self.track = deque(maxlen=13)
        self.closed = False

    @staticmethod
    def _supports(b, q, rolling):
        def match(a, b):
            return a == b or (a in (2, 5, 7) and b in (2, 5, 7))

        small = (
            b.label == 0 and b.bottom - b.top <= 92 and b.right - b.left <= 40 and b.bottom <= 531
        )
        if not match(q.label, b.label) or q.score < (0.24 if small else 0.35):
            return False
        # The edge must have been static at rest. In the first few metres,
        # only outward drift is admissible and only from a prior static track.
        a = 1 if b.left > 960 else -1

        def near(x):
            return (x.left - 960) if a > 0 else (960 - x.right)

        shift = near(b) - near(q)
        if rolling:
            return (
                -9 <= shift <= 100
                and near(q) > (31 if small else 55)
                and abs(b.bottom - q.bottom) <= 65
                and abs(b.top - q.top) <= 70
            )
        return (
            abs(shift) <= (9 if small else 14)
            and abs(b.top - q.top) <= 13
            and abs(b.bottom - q.bottom) <= 13
            and abs((q.right - q.left) - (b.right - b.left)) <= 20
        )

    def observe(self, t, boxes, p, pr, heading, primary):
        raw = tuple(boxes)
        if (
            self.closed
            or pr.along > 4.5
            or pr.lateral > 1.0
            or self.course.length < 16
            or (primary is not None and primary > 16)
        ):
            self.closed = True
            return DepartureView(raw)
        if (
            primary is None
            or primary < 0
            or abs(wrap(p.yaw - heading)) > 12
            or p.luma < 0.68
            or p.detail < 0.62
            or getattr(p, "broad", False)
            or (self.track and not 0 < t - self.track[-1][0] <= 285)
        ):
            self.track.clear()
            return DepartureView(raw)
        a = math.radians(p.yaw)
        c, s = math.cos(a), math.sin(a)
        delta = np.array([self.course.at(pr.along + k) for k in (3, 6, 9)]) - p.xy
        depth = 5 + delta @ np.array([c, s])
        u = 1030 * (delta @ np.array([-s, c])) / depth
        # An obvious turn away is necessary. A straight or ambiguous route
        # cannot use the exemption even with a very stable edge.
        side = 1 if u[1] > 0 else -1
        if not (
            np.all(depth > 5) and side * u[0] >= -12 and side * u[1] >= 108 and side * u[2] >= 225
        ):
            self.track.clear()
            return DepartureView(raw)
        visible = []
        outside = []
        crossing = []
        rest = primary == 0 and pr.along < 0.55
        for b in raw:
            if side == 1:
                gap = b.left - 960
                inner = 960 - b.right
            else:
                gap = 960 - b.right
                inner = b.left - 960
            flank = (
                b.label in (2, 5, 7)
                and gap >= 255
                and (b.right >= 1490 if side == 1 else b.left <= 430)
                and 655 <= b.bottom <= 875
                and b.right - b.left >= 88
            )
            bystander = (
                b.label == 0
                and gap >= 64
                and 489 <= b.bottom <= 546
                and 34 <= b.right - b.left <= 82
                and 103 <= b.bottom - b.top <= 175
            )
            # Distant players beside a parked scooter can split into two
            # narrow detections. Check each track separately. Require a much
            # larger image clearance at *all* three future waypoints.
            distant = (
                b.label == 0
                and gap >= 32
                and 13 <= b.right - b.left <= 40
                and 34 <= b.bottom - b.top <= 92
                and 487 <= b.bottom <= 531
                and side * u[0] >= 88
                and side * u[1] >= 198
                and side * u[2] >= 255
            )
            if (flank or bystander or distant) and b.score >= (0.24 if distant else 0.42):
                if rest:
                    history = [q for q in self.track if t - q[0] <= 690]
                    if (
                        len(history) >= 3
                        and t - history[0][0] >= 344
                        and all(
                            at_rest and sum(self._supports(b, z, False) for z in seen) == 1
                            for _, seen, _, at_rest in history
                        )
                    ):
                        outside.append(b)
                        continue
                elif self.track and sum(self._supports(b, z, True) for z in self.track[-1][2]) == 1:
                    outside.append(b)
                    continue
            visible.append(b)
            if (
                b.label in (1, 2, 3, 5, 6, 7)
                and b.score >= 0.38
                and b.bottom >= 495
                and 0 <= inner <= min(450, side * u[2] + 70)
                and b.right - b.left >= 58
            ):
                crossing.append(b)
        self.track.append((t, raw, tuple(outside), rest))
        return DepartureView(tuple(visible), tuple(outside), tuple(crossing))
