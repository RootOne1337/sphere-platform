"""Plan and verify a stop at the right edge of a reviewed game road.

This is static geometry, not an obstacle detector. A caller must first check
the actual scene. If feedback fails, release all input and report an unfinished
run. Never send open-loop commands to reach an inferred shoulder.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .black_russia_radar import Uncertain, wrap


@dataclass(frozen=True)
class Kerb:
    endpoint: tuple[float, float]
    heading: float
    right_edge: tuple[float, float]
    lane_width: float

    def inspect(self, xy, heading):
        rad = math.radians(self.heading)
        delta = np.subtract(self.right_edge, xy)
        if not (delta.shape == (2,) and np.all(np.isfinite(delta)) and math.isfinite(heading)):
            raise Uncertain("invalid_stop")
        normal = float(delta @ [math.sin(rad), -math.cos(rad)])
        along = float(delta @ [math.cos(rad), math.sin(rad)])
        return dict(
            to_edge_m=round(normal, 3),
            along_error_m=round(along, 3),
            within=bool(
                0.45 <= normal <= 2.65
                and abs(along) <= 3.2
                and abs(wrap(heading - self.heading)) < 19
            ),
        )


def approach(levels, entry, end, height, *, inset=1.65):
    """Sample both sides of a straight road every 2 m, beyond the endpoint too.

    levels(x, y) supplies candidate road heights. A single connected deck at
    the reviewed height is required. Reject broken verges, flares and junctions.
    """
    args = np.asarray([*entry, *end, height, inset], float)
    if args.shape != (6,) or not np.isfinite(args).all() or not 1.3 <= inset <= 2.0:
        raise Uncertain("invalid_approach")
    p = np.asarray(entry, float)
    length = math.dist(entry, end)
    if not 30 <= length <= 45:
        raise Uncertain("short_approach")
    axis = np.subtract(end, p) / length
    right = np.array([axis[1], -axis[0]])

    def surface(xy):
        return sum(abs(z - height) <= 1.15 for z in levels(*xy)) == 1

    def extent(center, direction):
        for i in range(1, 105):
            if not surface(center + direction * 0.25 * i):
                return 0.25 * (i - 0.5)
        raise Uncertain("no_edge")

    shape = []
    for dist in np.linspace(0, length + 8, int(math.ceil(length / 2)) + 5):
        c = p + axis * dist
        if not surface(c):
            raise Uncertain("no_road")
        shape.append([extent(c, right), extent(c, -right)])
    a = np.array(shape)
    widths = a.sum(axis=1)
    if (
        widths.min() < 7
        or widths.max() > 24
        or np.ptp(widths) > 2.0
        or np.max(np.ptp(a, axis=0)) > 1.65
        or np.max(abs(np.diff(a, axis=0))) > 1.3
    ):
        raise Uncertain("irregular_road")
    rx, lx = np.median(a, axis=0)
    if rx > lx + 1 or rx < inset - 0.3 or rx > 9:
        raise Uncertain("not_right_lane")
    shift = float(rx - inset)
    if shift > length * 0.14:
        raise Uncertain("lateral_budget")
    points = []
    for t in np.linspace(0, 1, 13):
        # Reach the edge parallel to the street, leaving a short straight tail.
        u = min(1.0, t / 0.85)
        q = p + axis * length * t + right * shift * u * u * (3 - 2 * u)
        if not all(surface(q + right * d) for d in (-0.68, 0, 0.68)):
            raise Uncertain("no_clearance")
        points.append(tuple(map(float, q)))
    return points, Kerb(
        points[-1],
        float(math.degrees(math.atan2(axis[1], axis[0]))),
        tuple(map(float, np.asarray(end) + right * rx)),
        float(np.median(widths)),
    )


def parked(kerb, observations):
    """Use two new post-release observations, never a requested stop as proof."""
    if len(observations) != 2:
        return False
    a, b = observations
    if not 250 <= b["ms"] - a["ms"] <= 3500 or math.dist(a["xy"], b["xy"]) > 0.55:
        return False
    return all(
        r["kmh"] == 0 and r["source"] == "fit" and kerb.inspect(r["xy"], r["dir"])["within"]
        for r in observations
    )
