"""Bind lower speed limits from a reviewed road to one verified local course."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .black_russia_course import Course
from .black_russia_radar import Uncertain
from .black_russia_ride import Envelope


def _positive_number(n):
    return (
        not isinstance(n, (bool, np.bool_))
        and isinstance(n, (float, int, np.floating, np.integer))
        and math.isfinite(n)
        and n >= 0
    )


@dataclass(frozen=True)
class RoadSpeeds:
    """A full-resolution reference, including its endpoint at rest in each direction.

    Source validation and object clearance still belong to the network planner.
    No allocation of new turn permissions, no searches across unrelated roads.
    """

    samples: np.ndarray

    def __post_init__(self):
        try:
            a = np.array(self.samples, dtype=np.float64, copy=True)
        except (ValueError, TypeError, OverflowError) as exc:
            raise Uncertain("speed_samples") from exc
        if (
            a.ndim != 2
            or a.shape[1] != 4
            or not 3 <= len(a) <= 80000
            or not np.isfinite(a).all()
            or abs(a[:, :2]).max() > 3500
            or a[0, 2] != 0
            or a[-1, 2] < 4
            or a[0, 3] != 0
            or a[-1, 3] != 0
            or np.any(a[1:-1, 3] <= 0)
            or np.any(a[:, 3] > 48)
        ):
            raise Uncertain("speed_samples")
        step = np.diff(a[:, 2])
        distance = np.linalg.norm(np.diff(a[:, :2], axis=0), axis=1)
        if (
            np.any(step < 0.0099)
            or np.any(step > 1.55)
            or not np.allclose(step, distance, rtol=0.0, atol=0.00005)
        ):
            raise Uncertain("speed_arc")
        a.flags.writeable = False
        object.__setattr__(self, "samples", a)

    @classmethod
    def from_route(cls, route):
        if not route.ready:
            raise Uncertain("unreviewed_speeds")
        path = route.path
        return cls(np.column_stack((path.xyz[:, :2], path.along, path.kmh)))

    @classmethod
    def from_review(cls, record):
        if (
            record.get("geometry_pass") is not True
            or record.get("problems") not in ([], ())
            or record.get("columns") != ["x", "y", "z", "s", "kmh_ceiling"]
        ):
            raise Uncertain("unreviewed_speeds")
        try:
            a = np.asarray(record["samples"], dtype=np.float64)
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            raise Uncertain("speed_samples") from exc
        if a.ndim != 2 or a.shape[1] != 5 or not np.isfinite(a).all():
            raise Uncertain("speed_samples")
        return cls(a[:, [0, 1, 3, 4]])

    def section(self, course: Course, *, start: float):
        """Lock to a supplied arc position. Reject offsets that grow along the road."""
        a = self.samples
        if not _positive_number(start) or start + course.length > a[-1, 2] + 1.25:
            raise Uncertain("speed_start")
        # A gentle lateral correction can add length to the first few metres.
        # Estimate it at the far end of that interval, bounded by one metre.
        join = min(18.0, course.length)
        pos = course.at(join)
        candidates = np.maximum(
            0.0, np.minimum(a[-1, 2], start + join + np.linspace(-1.0, 1.0, 41))
        )

        def at(u):
            return np.column_stack([np.interp(u, a[:, 2], a[:, j]) for j in (0, 1)])

        correction = candidates[np.linalg.norm(at(candidates) - pos, axis=1).argmin()] - (
            start + join
        )
        if abs(correction) > 0.7 + 1.0e-6 or start + course.length + correction > a[-1, 2] + 0.16:
            raise Uncertain("speed_drift")

        def absolute(s):
            return s + start + np.minimum(s / join, 1.0) * correction

        # Inspect the bends inside every edge, including a long straight chord.
        ss = np.unique(
            np.r_[course.s, np.linspace(0, course.length, 1 + math.ceil(course.length / 0.5))]
        )
        local = np.column_stack([np.interp(ss, course.s, course.points[:, j]) for j in (0, 1)])
        err = np.linalg.norm(local - at(absolute(ss)), axis=1)
        allowed = np.interp(ss, [0, 4, 11, 18], [1.90, 1.90, 1.12, 0.54])
        if np.any(err > allowed):
            raise Uncertain("speed_geometry")
        points = course.points.copy()
        points.flags.writeable = False
        return BoundSpeeds(self, float(start), float(correction), points, join)


@dataclass(frozen=True)
class BoundSpeeds:
    source: RoadSpeeds
    start: float
    correction: float
    path: np.ndarray
    join: float

    def restrict(self, env: Envelope):
        """Lower only. A slower approach must never raise an existing limit."""
        if not np.array_equal(env.course.points, self.path):
            raise Uncertain("wrong_speed_course")
        a = self.source.samples
        at = self.start + env.s + self.correction * np.minimum(1.0, env.s / self.join)
        # Preview up to three grid cells, apart from the terminal zero.
        # Keep each interior minimum, even if a narrow curve is between grid points.
        preview = np.interp(at, a[:, 2], a[:, 3])
        interior = (
            (a[:, 2] >= at[0] - 0.01)
            & (a[:, 2] <= at[-1] + 3.25)
            & (a[:, 2] > 0)
            # Do not drag a 0.5 m rest sample back past the stop tolerance.
            # The terminal slowdown is propagated separately by v² ≤ 2 a s.
            & (a[:, 2] < a[-1, 2] - 1.50)
        )
        where = np.searchsorted(at, a[interior, 2])
        for lag in (0, 1, 2, 3):
            idx = where - lag
            valid = (idx >= 0) & (idx < len(at))
            np.minimum.at(preview, idx[valid], a[interior, 3][valid])
        # Static boundary speed is zero. At the first two metres the pilot
        # needs a crawl reference to move from rest. Final braking is separate.
        cap = np.minimum(env.cap, np.maximum(np.where(at < 2.0, 7.0, 0.0), 0.955 * preview))
        brake = 2.0 * 1.8 * 3.6**2 * env.s
        smooth = np.minimum.accumulate((cap * cap + brake)[::-1])[::-1] - brake
        env.cap = np.minimum(cap, np.sqrt(np.maximum(0.0, smooth)))
