"""Lightweight visual evidence from vertical edges above the avatar.

The profile is computed by the instrument on the foreground frame. It never
contains a video or the game chat. Treat detections as geometric warnings,
not object identities or proof that the rest of the walkway is unobstructed.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

START = 320
WIDTH = 1280
ROWS = 14


def profile(frame):
    """Reference for replay of the exact 14 scanlines reduced on Android."""
    if frame.shape != (1080, 1920, 3) or frame.dtype != np.uint8:
        raise ValueError("wrong_frame")
    a = frame[267 : 267 + 12 * ROWS : 12, START : START + WIDTH].astype("i4")
    g = (a[:, :, 2] * 77 + a[:, :, 1] * 150 + a[:, :, 0] * 29 + 128) >> 8
    diff = np.zeros_like(g)
    diff[:, 2:-2] = g[:, 4:] + g[:, 3:-1] - g[:, :-4] - g[:, 1:-3]
    return np.array(
        [(diff < -44).sum(axis=0), (diff > 44).sum(axis=0), g.sum(axis=0) // ROWS], dtype=np.uint8
    )


@dataclass(frozen=True)
class Upright:
    center: float
    width: int
    votes: int


def edges(p):
    """Pair the near vertical sides of a dark upright region in the scene."""
    if p.shape != (3, WIDTH) or p.dtype != np.uint8 or np.max(p[:2]) > ROWS:
        raise ValueError("bad_profile")
    candidates = []
    for weights in p[:2]:
        points = np.flatnonzero(weights >= 8)
        peaks = []
        for group in np.split(points, np.flatnonzero(np.diff(points) > 2) + 1):
            if len(group):
                subset = group[weights[group] == weights[group].max()]
                peaks.append(int(round(float(np.mean(subset)))))
        candidates.append(peaks)
    neg, pos = candidates
    if len(neg) > 48 or len(pos) > 48:
        return []
    found = []
    for a in neg:
        for b in pos:
            if b <= a + 9:
                continue
            if b > a + 104:
                break
            left = p[2, max(0, a - 6) : a - 2]
            right = p[2, b + 3 : b + 7]
            dark = p[2, a + 2 : b - 1]
            if (
                len(left) == 4
                and len(right) == 4
                and np.median(dark) < 177
                and min(left.mean(), right.mean()) > np.median(dark) + 13
            ):
                found.append(Upright(START + (a + b) * 0.5, b - a, int(min(p[0, a], p[1, b]))))
                break
    return found


class Warnings:
    """Track apparent growth and bearing, ignoring uprights sweeping to the side."""

    def __init__(self):
        self.previous = []

    def step(self, ms, objects):
        # A snowflake or two overlapping vertical edges can generate an extra
        # wide pairing while the original thin pole remains unchanged. Associate
        # all candidates together so that an existing pole has only one future.
        visible = [v for v in objects if abs(v.center - 960) <= 395 and v.width >= 12]
        proposals = []
        for j, item in enumerate(visible):
            for i, trace in enumerate(self.previous):
                t, x, w = trace[-1]
                if (
                    0 < ms - t <= 600
                    and abs(x - item.center) <= 108
                    and 0.79 * w <= item.width <= 1.93 * w
                ):
                    proposals.append((abs(x - item.center) + 3 * abs(w - item.width), i, j))
        assigned = {}
        taken = set()
        for _, i, j in sorted(proposals):
            if i not in taken and j not in assigned:
                taken.add(i)
                assigned[j] = self.previous[i]
        current = []
        for j, item in enumerate(visible):
            trail = [v for v in assigned.get(j, ()) if ms - v[0] < 1220]
            current.append([*trail, (ms, item.center, item.width)])
        self.previous = current
        level = 0
        for trace in current:
            _, x, w = trace[-1]
            if len(trace) < 2 or w < 19:
                continue
            prev = trace[0]
            coming = abs(x - 960) < 95 or abs(prev[1] - 960) - abs(x - 960) > 8
            growth = w - prev[2]
            if not coming or growth < 2:
                continue
            if abs(x - 960) < 310:
                level = max(1, level)
            if len(trace) >= 3 and growth >= 5 and w >= 36 and abs(x - 960) < 216:
                level = 2
        return level
