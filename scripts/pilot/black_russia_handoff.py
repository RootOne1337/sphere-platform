"""A short, optional preview of the next *reviewed* vehicle leg at an internal join.

The destination and arrival tolerance are unchanged. Never invent road beyond a
terminal, extend a parking bay, or extrapolate a tangent across a map gap.
"""

from __future__ import annotations

import math

import numpy as np

from .black_russia_course import Course
from .black_russia_radar import Uncertain


def splice_preview(incoming, outgoing, *, through: bool = False, length: float = 0.85):
    """Return control points only. Assess arrival at the original final point.

    Both fragments are sampled in world metres. Only use at a boundary inside
    one reviewed road, with an explicit continuation for the same vehicle.
    """
    base = Course(incoming, vehicle=True)
    if type(through) is not bool:
        raise Uncertain("invalid_handoff")
    if not through or outgoing is None:
        return base.points.copy()
    if type(length) not in (int, float) or not 0.1 <= length <= 1.0:
        raise Uncertain("invalid_preview")
    nxt = Course(outgoing, vehicle=True)
    if math.dist(base.points[-1], nxt.points[0]) > 1e-4:
        raise Uncertain("handoff_gap")

    # Include the last and first few metres, so a kink cannot be hidden
    # by an apparently straight long chord.
    def direction(v):
        return math.atan2(v[1], v[0])

    incoming_vec = base.points[-1] - base.at(base.length - 1.6)
    if np.linalg.norm(incoming_vec) < 1.50:
        raise Uncertain("handoff_bend")
    axis = direction(incoming_vec)
    headings = [direction(v) for v in base.delta[base.s[1:] > base.length - 1.6]]
    headings.extend(direction(v) for v in nxt.delta[nxt.s[:-1] < 1.6])
    if any(math.cos(a - axis) < math.cos(math.radians(22)) for a in headings):
        raise Uncertain("handoff_bend")
    tail = nxt.points[(nxt.s > 0) & (nxt.s < length - 1e-4)]
    pts = np.vstack((base.points, tail, nxt.at(length)))
    return Course(pts, vehicle=True).points
