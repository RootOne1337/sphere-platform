"""Short-horizon scooter speed and steering policy for a reviewed game route.

The position is projected onto the route before making a decision. A future
curve limits the speed now, so a turn does not need a burst of repeated taps.
This module is pure, with no screen capture, timers, sockets, or input.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .black_russia_course import Course
from .black_russia_radar import Uncertain, wrap


@dataclass(frozen=True)
class Pace:
    speed: float
    look: float
    tight: bool


class Envelope:
    """Metres along route -> speed ceiling in km/h and steering horizon."""

    def __init__(self, course: Course, cruise: float = 33.0, *, highway=()):
        if not math.isfinite(cruise) or not 16 <= cruise <= 36:
            raise Uncertain("cruise_limit")
        self.course = course
        # A metre-spaced grid covers the whole polyline, including the endpoint.
        self.s = np.linspace(0.0, course.length, int(math.ceil(course.length)) + 1)

        def points(s):
            return np.column_stack([np.interp(s, course.s, course.points[:, i]) for i in [0, 1]])

        mid = points(self.s)
        before = mid - points(self.s - 5)
        after = points(self.s + 5) - mid
        arcs = np.rad2deg(
            np.arctan2(
                before[:, 0] * after[:, 1] - before[:, 1] * after[:, 0],
                np.sum(before * after, axis=1),
            )
        )
        self.bend = np.abs(arcs)
        self.bend[(self.s < 1) | (self.s > course.length - 1)] = 0.0
        cap = np.minimum(
            cruise,
            np.interp(self.bend, [0, 3, 7, 12, 18, 26, 38, 70], [36, 36, 30, 25, 21, 18, 15, 12]),
        )
        # High speed is opt-in and measured along the reviewed right lane.
        # Return to normal pace before turnouts, barriers and the end of a run.
        self.highway = tuple(highway)
        previous = -1.0
        for start, end in self.highway:
            if not (
                math.isfinite(start)
                and math.isfinite(end)
                and 0 <= start < end <= course.length
                and end - start >= 75
                and previous <= start
                and cruise >= 33
            ):
                raise Uncertain("highway_range")
            previous = end
            inside = (self.s >= max(35, start + 6)) & (self.s <= min(end - 18, course.length - 68))
            # Do not let two small chords hide a bend inside the sector.
            bends = np.maximum.reduce(
                [np.interp(self.s + delta, self.s, self.bend) for delta in np.arange(-3, 19, 1)]
            )
            lift = np.interp(bends, [0, 0.8, 2.4], [43, 43, cruise])
            cap = np.where(inside & (bends < 2.4), np.maximum(cap, lift), cap)
        # A short settling zone for the final steering adjustment.
        cap = np.minimum(
            cap,
            np.interp(
                course.length - self.s, [0, 1, 6, 14, 25, 45, 68], [8, 9, 13, 16, 24, 36, 43]
            ),
        )
        # Coast through declining speed targets. Preview 2.5 m of command lag.
        preview = np.minimum.reduce([np.interp(self.s + d, self.s, cap) for d in (0.0, 1.25, 2.5)])
        for i in range(len(preview) - 2, -1, -1):
            preview[i] = min(
                preview[i],
                math.sqrt(preview[i + 1] ** 2 + 2.0 * 2.2 * 3.6**2 * (self.s[i + 1] - self.s[i])),
            )
        self.cap = preview

    def motorway(self, along):
        return any(start <= along <= end for start, end in self.highway)

    def pace(self, along: float, kmh: float) -> Pace:
        if not 0 <= along <= self.course.length or not 0 <= kmh <= 50:
            raise Uncertain("speed_state")
        v = float(np.interp(along, self.s, self.cap))
        bend = float(np.max(self.bend[(self.s >= along - 2) & (self.s <= along + 8)]))
        tight = bend >= 33.0
        look = (
            4.5
            if tight
            else (
                5.6
                if bend >= 18 or self.course.length - along < 15
                else min(9.0, max(6.0, kmh * 0.33))
            )
        )
        return Pace(v, look, tight)


def target(pace: Pace, turn: float, lateral: float, along: float) -> float:
    """Use a smooth heading correction instead of a speed step at 6 degrees."""
    return float(
        min(
            pace.speed,
            np.interp(abs(turn), [0, 3, 6, 12, 25, 50], [43, 43, 36, 27, 17, 12]),
            np.interp(lateral, [0, 0.5, 1.1, 1.9, 3.0], [43, 43, 36, 24, 13]),
            np.interp(along, [0, 13, 32, 42], [17, 24, 36, 43]),
        )
    )


def steer(turn, heading, rows, remaining, *, tight=False):
    if remaining <= 3.5 or abs(turn) <= 3.9:
        return 0
    lead = wrap(heading - rows[-2]["dir"]) * 0.5 if len(rows) >= 2 else 0
    adjusted = turn - 1.12 * lead
    if abs(adjusted) <= 4:
        return 0
    limit = 61 if tight else 53
    value = round(-adjusted * (1.72 if tight else 1.48))
    return max(-limit, min(value, limit)) if abs(value) > 6 else 0


def pedal(ms, kmh, goal, left, rows, *, trusted=True, highway=False):
    """Emit one short brake pulse, then wait for a fresh gauge observation.

    The native speed display lags the contact by about 2-3 observations. Never
    send a second brake pulse while the first one can still be in flight.
    """
    if (
        kmh is None
        or not 0 <= kmh < (48 if highway else 42)
        or not 0 <= goal <= (43 if highway else 36)
        or not left >= 0
    ):
        return 0
    if rows and (ms <= rows[-1]["ms"] or ms - rows[-1]["ms"] > 375):
        return 0
    recent = rows[-8:]
    if any(row["power"] == -1 and ms - row["ms"] < 485 for row in recent):
        return 0
    if kmh >= 6 and (left < 0.55 + 0.079 * kmh or kmh > goal + 7.5 or (highway and kmh >= 45)):
        return -1
    if not trusted or left <= 2.4 or (left <= 3.3 and kmh >= 4):
        return 0
    # Close to the desired speed, coast instead of feeding the next overshoot.
    if len(recent) >= 4 and all(r["power"] == 1 for r in recent[-4:]):
        # A steep ascent can lose most of its momentum in a single neutral tick.
        # Only extend a live low-speed burst on independently observed clear road.
        # Retain two hard bounds below the Android contact watchdog (840 ms).
        run = recent[-4:]
        if len(recent) >= 5 and recent[-5]["power"] == 1:
            run = recent[-6:] if len(recent) >= 6 and recent[-6]["power"] == 1 else recent[-5:]
        if not (
            len(run) in (4, 5)
            and ms - run[0]["ms"] <= 635
            and 0 <= kmh <= 20
            and goal >= kmh + 8
            and left > 12
            and all(
                r.get("source") == "fit"
                and r.get("meter") == "ocr"
                and r.get("road") == "watch"
                and r["power"] == 1
                and 0 <= r["v"] <= 20
                and abs(r["off"]) < 1.15
                and abs(r["turn"]) <= 15
                for r in run
            )
            and run[-1]["s"] - run[0]["s"] > 0.15
            and all(0 < b["ms"] - a["ms"] <= 165 for a, b in zip(run, run[1:]))
            and ms - run[-1]["ms"] <= 165
        ):
            return 0
    if recent and recent[-1]["power"] == 1:
        if ms - recent[-1]["ms"] > 230:
            return 0
        if kmh >= goal - 3.8:
            return 0
    return int(kmh < goal - 2.8)
