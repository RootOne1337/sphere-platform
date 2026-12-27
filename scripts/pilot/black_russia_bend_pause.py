"""Short neutral observation after a measured, brake-induced stop on a bend.

Nothing here authorizes a pedal command. The first clear frame after qualification
still goes through the normal clearance, heading, speed and end-of-leg checks.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .black_russia_radar import wrap


@dataclass
class BendPause:
    first: int
    direction: float
    yaw: float
    position: tuple[float, float]
    previous: int | None = None
    clear_since: int | None = None
    count: int = 0
    ready: bool = False
    finished: bool = False

    @classmethod
    def after_brake(cls, rows, latch, ms, pose, direction, turn):
        """A low-speed brake must immediately precede the first measured zero."""
        if len(rows) < 3 or latch is None:
            return None
        a, b = rows[-2:]
        if not (
            a.get("road") == "coast"
            and a.get("power") == 0
            and b.get("road") == "brake"
            and b.get("power") == -1
            and b["ms"] == latch
            and 0 < b["ms"] - a["ms"] <= 285
            and 0 < ms - b["ms"] <= 285
            and 18 <= abs(turn) <= 38
            and all(
                r.get("meter") == "ocr"
                and r.get("source") == "fit"
                and r.get("v") is not None
                and 4 <= r["v"] <= 15
                and r["turn"] * turn > 0
                and abs(r["turn"] - turn) <= 13
                and abs(r["off"]) < 0.85
                and r["score"] >= 0.72
                and r["fine"] >= 0.68
                for r in (a, b)
            )
            and b["steer"] * turn < 0
            and abs(wrap(b["dir"] - direction)) <= 9
            and abs(wrap(b["yaw"] - pose.yaw)) <= 6
            and math.dist(pose.xy, (b["x"], b["y"])) <= 0.92
        ):
            return None
        return cls(ms, direction, pose.yaw, tuple(pose.xy))

    def observe(self, ms, pose, direction, turn, offset, speed, ahead, boxes, crossing):
        # The camera can lag the scooter during a turn. Require the projected
        # first three metres to be visible with margin on both sides.
        dx, dy = ahead[0] - pose.xy[0], ahead[1] - pose.xy[1]
        a = math.radians(pose.yaw)
        c, s = math.cos(a), math.sin(a)
        depth = 5 + dx * c + dy * s
        skew = wrap(pose.yaw - direction)
        if self.finished or not (
            0 <= ms - self.first < 3950
            and (
                (self.previous is None and ms == self.first)
                or (self.previous is not None and 0 < ms - self.previous <= 285)
            )
            and speed == 0
            and not getattr(pose, "broad", False)
            and pose.luma >= 0.72
            and pose.detail >= 0.68
            and math.dist(self.position, pose.xy) <= 0.37
            and abs(wrap(self.direction - direction)) <= 3
            and abs(wrap(self.yaw - pose.yaw)) <= 4
            and abs(offset) < 0.85
            and abs(skew) <= 22
            and abs(turn) <= 38
            and (abs(skew) <= 12 or skew * turn < 0)
            and 6.6 <= depth <= 8.6
            and abs(1030 * (dy * c - dx * s)) <= depth * 388
        ):
            self.finished = True
            return "stop"
        self.previous = ms
        # Use raw boxes, including any that an earlier launch view discounted.
        # Cover the full width in the direction of the turn, plus a buffer
        # on the other side. New evidence invalidates even a qualified wait.
        if crossing or any(
            b.risk(skew)
            or (
                not b.own
                and b.label in (0, 1, 2, 3, 5, 6, 7)
                and b.score >= 0.27
                and b.bottom >= 460
                and (b.left <= 1190 if turn > 0 else b.right >= 730)
            )
            for b in boxes
        ):
            self.clear_since = None
            self.count = 0
            self.ready = False
            return "wait"
        if self.ready:
            self.finished = True
            return "release"
        if self.clear_since is None:
            self.clear_since = ms
        self.count += 1
        self.ready = self.count >= 5 and ms - self.clear_since >= 620
        return "ready" if self.ready else "wait"
