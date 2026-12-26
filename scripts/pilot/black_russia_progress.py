"""Advisory progress across reviewed legs of one foreground game journey.

Feed existing observations in monotonic milliseconds. No polling, game input,
restart, rental, coordinate query or permission to move. Keep one instance
for the fixed world goal, even when changing routes or modes of transport.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

_FAILURES = ("blocked", "displaced", "stall")
_EVENTS = ("sample", "start", "end", "arrived", *_FAILURES)


@dataclass(frozen=True)
class Advice:
    kind: str
    reason: str
    failures: int
    elapsed_ms: int
    extent_m: float


def _point(xy):
    return (
        isinstance(xy, (tuple, list))
        and len(xy) == 2
        and all(type(v) in (int, float) and -3500 <= v <= 3500 for v in xy)
    )


class Progress:
    """Track physical displacement and improvement toward a fixed destination.

    A rectangle bounds every observed position since the last substantial
    advance. Its diagonal overestimates the cluster diameter, so an uncertain
    size can defer escalation. Space and work per sample are constant.
    """

    def __init__(self, goal, *, diameter_m=75, stuck_ms=480_000):
        if not _point(goal):
            raise ValueError("invalid_goal")
        if (
            type(diameter_m) not in (int, float)
            or not 50 <= diameter_m <= 100
            or type(stuck_ms) is not int
            or not 420_000 <= stuck_ms <= 600_000
        ):
            raise ValueError("invalid_stuck_window")
        self._goal = tuple(goal)
        self._limit = diameter_m
        self._window = stuck_ms
        self._closed = None
        self._last = self._now = None
        self._attempt = self._since = None
        self._awaiting_end = False
        self._failures = 0
        self._extent = 0.0

    def _advice(self, kind, reason):
        elapsed = 0 if self._since is None else self._last - self._since
        return Advice(kind, reason, self._failures, elapsed, self._extent)

    def _close(self, reason):
        self._closed = reason
        return self._advice("hold", reason)

    def _region(self, ms, xy, left):
        x, y = xy
        if self._since is not None:
            a, b, c, d = self._bounds
            self._bounds = min(a, x), min(b, y), max(c, x), max(d, y)
            a, b, c, d = self._bounds
            self._extent = math.hypot(c - a, d - b)
            if self._extent <= self._limit and self._best - left < 12:
                return False
        # A new route's distance counter cannot improve this measurement.
        # Revisiting a previous best after circling the block cannot either.
        advanced = self._since is not None and self._best - left >= 12
        self._bounds = x, y, x, y
        self._extent = 0.0
        self._best = left
        self._since = ms
        self._failures = 0
        return advanced

    def observe(self, ms, xy, *, now_ms, verified, lease, event="sample"):
        """Use a fresh verified map fix and a currently valid foreground lease.

        Send 'start' with the first real movement command of a trial, never
        with a route proposal or probe. 'end' retires it without a failure.
        A confirmed 'blocked', 'displaced' or 'stall' retires it once. Plain
        samples, including those between trials, maintain spatial evidence.
        """
        if self._closed:
            return self._advice("hold", self._closed)
        if lease is not True:
            return self._close("lease")
        if verified is not True or not _point(xy):
            return self._close("unverified")
        if (
            type(ms) is not int
            or type(now_ms) is not int
            or ms < 0
            or not 0 <= now_ms - ms <= 2_000
            or self._last is not None
            and (not 0 < ms - self._last <= 30_000 or now_ms < self._now)
        ):
            return self._close("clock")
        if type(event) is not str or event not in _EVENTS:
            return self._close("unknown_event")
        self._last, self._now = ms, now_ms
        point = tuple(xy)
        left = math.dist(point, self._goal)
        if event == "arrived" or left <= 5:
            return self._close("verify_arrival")
        if event == "end" or event in _FAILURES:
            self._awaiting_end = False
        if event == "start" and self._attempt is None and not self._awaiting_end:
            self._attempt = self._moved = ms
            self._anchor = point
        if self._since is None and self._attempt is None:
            return self._advice("idle", "no_trial")
        advanced = self._region(ms, point, left)
        if self._attempt is None or event == "end":
            self._attempt = None
            return self._advice("idle", "between_trials")
        moved = math.dist(point, self._anchor) >= 2
        if moved:
            self._moved, self._anchor = ms, point
        # A loop can keep the local motion check alive indefinitely. Check
        # time spent inside the region during this actual trial as well.
        local_ms = ms - max(self._attempt, self._since)
        if event in _FAILURES or ms - self._moved >= 15_000 or local_ms >= 60_000:
            # A trial which just advanced or left this region is not a new
            # local failure. A repeated outcome has no active trial.
            counted = local_ms >= 250 and (self._attempt >= self._since or local_ms >= 60_000)
            if counted:
                self._failures += 1
            self._attempt = None
            if counted and self._failures >= 3 and ms - self._since >= self._window:
                self._closed = "already_advised"
                return self._advice("consider_fresh_spawn", "confined_retries")
            # A local idle warning cannot manufacture another trial while
            # the previous controls are still active.
            self._awaiting_end = event not in _FAILURES
            reason = event
            if self._awaiting_end:
                reason = "no_displacement" if ms - self._moved >= 15_000 else "local_loop"
            return self._advice("replan", reason)
        if advanced:
            return self._advice("progress", "closer_to_goal")
        if moved:
            return self._advice("moving", "displacement")
        return self._advice("idle", "within_jitter")
