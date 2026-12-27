"""Short slow departure alongside a surveyed, immobile game landmark.

A parked interactive prop has a large box over the *straight* camera ray.
Check both projected ends against the live image and the complete reviewed
turn against its surveyed face. Unsurveyed traffic retains its normal rules.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .black_russia_radar import Uncertain


@dataclass(frozen=True)
class BayEdge:
    left: tuple[float, float]
    right: tuple[float, float]

    approach: bool = False

    def bind(self, course):
        approach = self.approach
        if type(approach) is not bool:
            raise Uncertain("invalid_face")
        segment = np.asarray((self.left, self.right), dtype=float)
        if segment.shape != (2, 2) or not np.isfinite(segment).all():
            raise Uncertain("invalid_face")
        span = segment[1] - segment[0]
        if not 4 <= np.linalg.norm(span) <= 14 or course.length < 18:
            raise Uncertain("invalid_face")
        # Sample at <=25 cm from rest until past the entire prop. Include
        # segment endpoints and test the open side of the projected corner.
        horizon = 52 if approach else 26
        s = np.linspace(0, min(horizon, course.length), 4 * horizon + 1)
        path = np.stack([np.interp(s, course.s, col) for col in course.points.T], axis=-1)
        rel = path - segment[0]
        part = rel @ span / (span @ span)
        gap = np.linalg.norm(rel - np.clip(part, 0, 1)[:, None] * span, axis=1)
        nearest = int(np.argmin(gap))
        if approach:
            # The vanishing point can lag the steering by 35 degrees. Use a
            # larger margin than for a departure directly beside a prop.
            at = float(s[nearest])
            if not (
                16 <= gap[0] <= 47
                and 13 <= at <= 43
                and gap[nearest] >= 4.1
                and part[nearest] < -0.32
                and gap[-1] >= 7.0
                and np.all(np.diff(gap[: max(1, nearest - 16)]) <= 0.05)
            ):
                raise Uncertain("unsafe_approach")
            return PassWindow(segment, at + 2, max(0.0, at - 22.0))
        if not (
            6 <= gap[0] <= 15
            and gap[nearest] >= 2.70
            and 4 <= s[nearest] <= 15
            and gap[-1] >= 7
            and part[nearest] < -0.15
        ):
            raise Uncertain("unsafe_face")
        return PassWindow(segment, float(s[nearest] + 2))


@dataclass(frozen=True)
class PassWindow:
    segment: np.ndarray
    end: float
    approach_from: float | None = None

    def match(self, boxes, pose, *, lateral, along, speed, age):
        if not (
            0 <= age <= (16500 if self.approach_from is not None else 8000)
            and (self.approach_from or 0.0) <= along <= self.end
            and 0 <= lateral <= 1.05
            and speed is not None
            and 0 <= speed <= 19
            and pose.detail >= 0.57
            and pose.luma >= 0.61
            and not getattr(pose, "broad", False)
        ):
            return None
        a = math.radians(pose.yaw)
        c, s = math.cos(a), math.sin(a)
        delta = self.segment - np.asarray(pose.xy)
        depth = 5 + delta @ np.array([c, s])
        if not (np.all(depth > 3) and np.all(depth < 25)):
            return None
        u = 960 - 1030 * (delta @ np.array([-s, c])) / depth
        # The exposed nose must be visible. The second edge can leave
        # the 1088 px detector crop on the right as the scooter turns left.
        if not 435 <= u[0] <= 1360 or not u[1] - u[0] >= 245:
            return None
        visible = min(1504, u[1])
        candidates = [
            b
            for b in boxes
            if b.label in (5, 7)
            and b.score >= 0.48
            and b.top <= 385
            and (455 if self.approach_from is not None else 465) <= b.bottom <= 644
            and b.right - b.left >= 172
            and abs(b.left - u[0]) <= 73
            and abs(b.right - visible) <= 90
        ]
        return candidates[0] if len(candidates) == 1 else None

    def coast_match(self, boxes, pose, *, rows, ms, lateral, along, speed, age):
        """Keep a surveyed face for at most two neutral ticks during a digit dropout."""
        if not (
            len(rows) >= 2
            and speed is not None
            and 1 <= speed <= 14
            and lateral <= 0.65
            and pose.luma >= 0.69
            and pose.detail >= 0.66
        ):
            return None
        face = self.match(boxes, pose, lateral=lateral, along=along, speed=speed, age=age)
        if face is None or face.score < 0.60:
            return None
        primary = 0
        newer = (ms, along, pose.yaw, face.left, face.right, pose.xy)
        for previous in reversed(rows[-3:]):
            marker = previous.get("landmark")
            if (
                not marker
                or marker[0] not in (5, 7)
                or previous.get("source") != "fit"
                or previous.get("road") != "watch"
                or previous.get("power") not in (0, 1)
                or previous.get("meter") not in ("ocr", "contrast")
                or not 1 <= previous["v"] <= 15
            ):
                return None
            delta = newer[0] - previous["ms"]
            xy = (previous["x"], previous["y"])
            if not (
                0 < delta <= 245
                and ms - previous["ms"] <= 590
                and -0.04 <= newer[1] - previous["s"] <= delta * 0.005 + 0.14
                and math.dist(newer[5], xy) <= delta * 0.005 + 0.20
                and abs(math.remainder(newer[2] - previous["yaw"], 360)) <= 5.0
                and abs(newer[3] - marker[1]) <= 50
                and abs(newer[4] - marker[2]) <= 55
            ):
                return None
            if previous["meter"] == "contrast":
                if primary or previous.get("power") != 0 or not previous.get("bay_coast"):
                    return None
            else:
                if not primary and (ms - previous["ms"] > 345 or abs(previous["v"] - speed) > 5):
                    return None
                primary += 1
                if primary == 2:
                    return face
            newer = (previous["ms"], previous["s"], previous["yaw"], marker[1], marker[2], xy)
        return None
