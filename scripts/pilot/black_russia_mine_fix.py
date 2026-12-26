"""Passive two- or three-view mine fixes from validated pin pairs.

All coordinates and displacement vectors use the same local XY axes in metres.
The caller supplies absolute camera azimuths and verifies task continuity.
There is no north reference in a lone HUD arrow. No device I/O or movement.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations
from numbers import Real

import numpy as np

from .black_russia_mine_heading import marker_offset
from .black_russia_mine_target import Target, check_pair
from .black_russia_radar import Uncertain, wrap

XY = tuple[float, float]


@dataclass(frozen=True)
class Sight:
    """One settled view of one task instance. Both samples must be fresh."""

    first: Target
    second: Target
    track: str
    pose: str
    yaw_deg: float
    max_vertical_m: float
    yaw_error_deg: float


@dataclass(frozen=True)
class Fix:
    """Conditional geometric envelope, including the supplied reference error."""

    x: float
    y: float
    radius_m: float
    residual_m: float
    cross_track_m: float

    @property
    def xy(self) -> XY:
        return self.x, self.y


@dataclass(frozen=True)
class _Ray:
    bearing: float
    forward: np.ndarray
    along: tuple[float, float]
    side: float


def _bounded(value, low, high):
    return isinstance(value, Real) and not isinstance(value, bool) and low <= value <= high


def _point(value):
    if (
        not isinstance(value, (tuple, list, np.ndarray))
        or (isinstance(value, np.ndarray) and value.ndim != 1)
        or len(value) != 2
        or not all(_bounded(v, -10000, 10000) for v in value)
    ):
        raise Uncertain("invalid_mine_xy")
    return np.asarray(value, dtype=float)


def _ray(sight):
    if not isinstance(sight, Sight) or not all(
        type(label) is str and 0 < len(label.strip()) <= 96 for label in (sight.track, sight.pose)
    ):
        return None
    if not (
        _bounded(sight.yaw_deg, -180, 180)
        and _bounded(sight.max_vertical_m, 0, 5)
        and _bounded(sight.yaw_error_deg, 1, 5)
    ):
        return None
    for target in (sight.first, sight.second):
        if (
            not isinstance(target, Target)
            or type(target.kind) is not str
            or type(target.evidence) is not str
            or type(target.x) is not int
            or type(target.y) is not int
            or not _bounded(target.x, 220, 1700)
            or not _bounded(target.y, 350, 560)
            or target.clipped is not False
            or not _bounded(target.score, 0.9, 1)
            or not _bounded(target.digit_score, 0.94, 1)
        ):
            return None
    pin = check_pair(sight.first, sight.second)
    if pin is None:
        return None
    a, b = marker_offset(sight.first), marker_offset(sight.second)
    if a is None or b is None:
        return None
    # The HUD may report horizontal or slant range, rounded or truncated.
    # Bound both, without assuming the pin's height equals the avatar's.
    d = pin.metres
    low = math.sqrt((d - 1) ** 2 - sight.max_vertical_m**2)
    high = d + 1
    bearing = wrap(sight.yaw_deg + (a + b) / 2)
    angle = math.radians(bearing)
    # marker_offset applies the third-person model at displayed range d.
    # Bound the extra setback correction over the range interval, for |sin beta| <= 1.
    setback = 2.525
    range_error = math.asin(setback / low) - math.asin(setback / d)
    half = math.radians(sight.yaw_error_deg + 0.5 + abs(a - b) / 2) + range_error
    return _Ray(
        bearing,
        np.array([math.cos(angle), math.sin(angle)]),
        (low * math.cos(half), high),
        high * math.sin(half),
    )


def observe(
    first: Target | None,
    second: Target | None,
    *,
    track: str,
    pose: str,
    yaw_deg: float,
    max_vertical_m: float = 2.5,
    yaw_error_deg: float = 2.0,
) -> Sight | None:
    """Bind a confirmed pin to a pose. Change track at every reassignment.

    yaw_deg is a world XY azimuth, positive counterclockwise from east.
    max_vertical_m bounds the absolute difference of HUD distance endpoints.
    """
    if first is None or second is None:
        return None
    sight = Sight(first, second, track, pose, yaw_deg, max_vertical_m, yaw_error_deg)
    return sight if _ray(sight) is not None else None


def _views(sights):
    if not isinstance(sights, Sequence) or not 2 <= len(sights) <= 3:
        raise Uncertain("need_two_or_three_views")
    rays = [_ray(s) for s in sights]
    if any(r is None for r in rays):
        raise Uncertain("invalid_mine_sight")
    if len({(s.track, s.second.kind) for s in sights}) != 1:
        raise Uncertain("changed_target")
    if len({id(t) for s in sights for t in (s.first, s.second)}) != 2 * len(sights):
        raise Uncertain("reused_sample")
    return rays


def _baseline(sights, rays, points, error):
    if len({s.pose for s in sights}) != len(sights):
        raise Uncertain("repeated_pose")
    best = 0.0
    for i, j in combinations(range(len(points)), 2):
        delta = points[j] - points[i]
        if np.linalg.norm(delta) <= 2 * error + 0.25:
            raise Uncertain("repeated_pose")
        transverse = min(
            abs(delta[1] * r.forward[0] - delta[0] * r.forward[1]) for r in (rays[i], rays[j])
        )
        best = max(best, float(transverse))
    # Leave 1.25 m of lateral separation after allowing both endpoints to move.
    if best < 1.25 + 2 * error:
        raise Uncertain("insufficient_cross_track")
    return best


def _clip(vertices, axis, bound):
    """Intersect a convex polygon with dot(axis, XY) <= bound."""
    result = []
    prev = vertices[-1]
    old = float(axis @ prev - bound)
    for point in vertices:
        new = float(axis @ point - bound)
        if (old <= 0) != (new <= 0):
            result.append(prev + (point - prev) * (old / (old - new)))
        if new <= 0:
            result.append(point)
        prev, old = point, new
    if len(result) < 3:
        raise Uncertain("inconsistent_rays")
    return result


def _solve(rays, origins, direction, error, common, cross_track, limit):
    if not _bounded(limit, 0.1, 6):
        raise Uncertain("invalid_radius_limit")
    # Each rectangle encloses an annular sector. Do not average away shared
    # anchor uncertainty, or delete an outlier to manufacture agreement.
    polygon = None
    centres = []
    min_area = math.inf
    for ray, origin, noise in zip(rays, origins, error, strict=True):
        u = direction * ray.forward
        v = np.array([-u[1], u[0]])
        low, high = ray.along[0] - noise, ray.along[1] + noise
        width = ray.side + noise
        centres.append(origin + (low + high) / 2 * u)
        min_area = min(min_area, 2 * width * (high - low))
        if polygon is None:
            polygon = [
                origin + r * u + w * v
                for r, w in ((low, -width), (high, -width), (high, width), (low, width))
            ]
        else:
            for axis, offset in ((u, high), (-u, -low), (v, width), (-v, width)):
                polygon = _clip(polygon, axis, axis @ origin + offset)
    # Reject tiny overlaps between contradictory boxes before computing the centroid.
    vertices = np.asarray(polygon)
    base = vertices.mean(axis=0)
    a = vertices - base
    b = np.roll(a, -1, axis=0)
    area2 = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    # The shoelace sum is twice the area. Require at least 20% of the smallest input.
    if area2.sum() < 0.4 * min_area:
        raise Uncertain("inconsistent_rays")
    xy = base + (area2[:, None] * (a + b)).sum(0) / (3 * area2.sum())
    radius = float(np.linalg.norm(vertices - xy, axis=1).max() + common)
    if not math.isfinite(radius) or radius > limit:
        raise Uncertain("uncertainty_too_large")
    residual = float(np.linalg.norm(np.asarray(centres) - xy, axis=1).max())
    return Fix(float(xy[0]), float(xy[1]), radius, residual, cross_track)


def _positions(points, count):
    if (
        not isinstance(points, (tuple, list, np.ndarray))
        or (isinstance(points, np.ndarray) and points.ndim != 2)
        or len(points) != count
    ):
        raise Uncertain("missing_positions")
    return np.stack([_point(p) for p in points])


def fix_target(
    sights: Sequence[Sight],
    observers_xy: Sequence[XY],
    *,
    position_error_m: float,
    max_radius_m: float = 3.0,
) -> Fix:
    """Intersect views of one stationary marker from distinct measured positions."""
    rays = _views(sights)
    if not _bounded(position_error_m, 0, 2):
        raise Uncertain("invalid_position_error")
    observers = _positions(observers_xy, len(sights))
    cross = _baseline(sights, rays, observers, position_error_m)
    return _solve(rays, observers, 1, [position_error_m] * len(sights), 0.0, cross, max_radius_m)


def fix_observer(
    sights: Sequence[Sight],
    landmark_xy: XY,
    *,
    landmark_error_m: float,
    stationary: bool,
    offsets_xy: Sequence[XY] | None = None,
    offset_error_m: float = 0.0,
    max_radius_m: float = 3.5,
) -> Fix:
    """Locate the last observer relative to a separately established landmark.

    For a camera-only turn, independently confirm a single fixed pose. For a
    walk, supply measured (earlier XY - final XY) offsets ending with (0, 0).
    Include the final approach or map uncertainty in landmark_error_m.
    """
    rays = _views(sights)
    landmark = _point(landmark_xy)
    if not _bounded(landmark_error_m, 0, 4) or not _bounded(offset_error_m, 0, 2):
        raise Uncertain("invalid_reference_error")
    if stationary is True:
        if offsets_xy is not None or offset_error_m or len({s.pose for s in sights}) != 1:
            raise Uncertain("unverified_stationary_pose")
        if len({s.second.metres for s in sights}) != 1:
            raise Uncertain("range_changed")
        for i, j in combinations(range(len(sights)), 2):
            if abs(wrap(sights[i].yaw_deg - sights[j].yaw_deg)) < 8:
                raise Uncertain("insufficient_turn")
            if abs(wrap(rays[i].bearing - rays[j].bearing)) > 3:
                raise Uncertain("bearing_changed")
        offsets = np.zeros((len(sights), 2))
        cross = 0.0
    elif stationary is False and offsets_xy is not None:
        offsets = _positions(offsets_xy, len(sights))
        if np.any(offsets[-1]):
            raise Uncertain("last_offset_must_be_zero")
        cross = _baseline(sights, rays, offsets, offset_error_m)
    else:
        raise Uncertain("missing_motion_reference")
    errors = [offset_error_m] * (len(sights) - 1) + [0.0]
    return _solve(rays, landmark - offsets, -1, errors, landmark_error_m, cross, max_radius_m)
