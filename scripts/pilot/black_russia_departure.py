"""Join a surveyed right-hand lane from a measured scooter bay.

Fit a tangent arc at the actual spawn position. Do not copy the orientation
from a previous rental. These are geometry and measurement functions only.
"""

from __future__ import annotations

import math

import numpy as np

from .black_russia_radar import Uncertain, wrap


def _forward(angle):
    u = math.radians(angle)
    return np.array([math.cos(u), math.sin(u)])


def exit_bay(xy, heading, lane):
    """Use a short lead and tangent right turn. The first leg must cover all bays.

    lane[0] and lane[1] bracket the allowed merge interval. The caller supplies
    the rest of the reviewed path. Never extrapolate around an unknown corner.
    """
    p = np.asarray(xy, float)
    path = np.asarray(lane, float)
    if (
        p.shape != (2,)
        or path.ndim != 2
        or path.shape[1] != 2
        or not 2 <= len(path) <= 2048
        or not np.isfinite(p).all()
        or not np.isfinite(path).all()
        or not math.isfinite(heading)
    ):
        raise Uncertain("invalid_bay")
    axis = path[1] - path[0]
    length = float(np.linalg.norm(axis))
    if not 22 <= length <= 135:
        raise Uncertain("invalid_departure_lane")
    axis /= length
    inbound = _forward(heading)
    right = np.array([axis[1], -axis[0]])
    change = wrap(math.degrees(math.atan2(axis[1], axis[0])) - heading)
    distance = float((p - path[0]) @ right)
    if not (-118 <= change <= -63 and 6.4 <= distance <= 13.5):
        raise Uncertain("unreviewed_bay")
    lead = min(1.7, distance * 0.15)
    entry = p + lead * inbound
    start_normal = np.array([inbound[1], -inbound[0]])
    radius = float((entry - path[0]) @ right) / (1 - float(start_normal @ right))
    if not 5.4 <= radius <= 14:
        raise Uncertain("departure_radius")
    centre = entry + radius * start_normal
    join = centre - radius * right
    along = float((join - path[0]) @ axis)
    if not 2 <= along <= length - 5:
        raise Uncertain("unreviewed_merge")
    intervals = math.ceil(abs(change) / 10)
    arc = [
        centre - radius * _forward(a - 90)
        for a in np.linspace(heading, heading + change, intervals + 1)
    ]
    tail = [
        a + (b - a) * t
        for a, b in zip([join, *path[1:-1]], path[1:], strict=True)
        for t in np.linspace(0, 1, max(1, math.ceil(float(np.linalg.norm(b - a)) / 26)) + 1)[1:]
    ]
    return np.asarray([p, *arc, *tail]).tolist()


def departure(trace, *, before_ms=0):
    """Distance is straight displacement from the bay, not odometry or route length."""
    if type(before_ms) is not int or before_ms < 0:
        raise ValueError("clock")
    result = {"first_gas_ms": None, "away_10_ms": None, "away_15_ms": None}
    if not trace:
        return result
    initial = trace[0]
    if initial.get("source") != "fit" or initial["v"] != 0:
        raise ValueError("initial_pose")
    prev = None
    for row in trace:
        t = row["ms"]
        if not math.isfinite(t) or prev is not None and t <= prev:
            raise ValueError("clock")
        prev = t
        elapsed = before_ms + t - initial["ms"]
        if row.get("power") == 1 and result["first_gas_ms"] is None:
            result["first_gas_ms"] = elapsed
        if row.get("source") != "fit" or result["first_gas_ms"] is None:
            continue
        displacement = math.hypot(row["x"] - initial["x"], row["y"] - initial["y"])
        if not math.isfinite(displacement):
            raise ValueError("pose")
        for threshold in (10, 15):
            key = f"away_{threshold}_ms"
            if displacement >= threshold and result[key] is None:
                result[key] = elapsed
    return result
