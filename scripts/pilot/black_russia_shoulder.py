"""One offline fresh start from a surveyed road shoulder.

No observation, device, timing, file or job lookup. The caller supplies the pose,
the destination, an independent static survey and a parking test. This is not a
continuation of an old trip or permission to move in a live scene.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from itertools import product

import numpy as np

from .black_russia_network import Route, _trip
from .black_russia_network_geometry import NoRoute, _at, _directions, _ground, lengths, profile
from .black_russia_network_replan import (
    _closures,
    _lateral_support,
    fit_stop,
    phase_problems,
    replan,
)


@dataclass(frozen=True)
class Pavement:
    """Measurements at one XY, matched to a particular floor.

    grade is the norm of the ground gradient (fraction). The last two
    measurements describe one obstacle-free cylinder, including overhead
    obstructions and excluding water. All lengths are in world metres.
    """

    floor_z: float
    road_z: float
    grade: float
    clear_radius: float
    headroom: float


@dataclass(frozen=True)
class ShoulderPlan:
    """The road projection is distinct from the beginning of the returned line."""

    route: Route
    lane_projection: tuple[float, float, float]
    side_m: float
    merge_index: int
    initial_error_deg: float
    minimum_clearance_m: float
    survey_samples: int

    @property
    def merge_m(self):
        return float(self.route.path.along[self.merge_index])

    @property
    def merge_lateral_at_16(self):
        return float(self.route.path.curvature[: self.merge_index + 1].max()) * (16 / 3.6) ** 2


def _measure(pavement, position):
    hit = pavement(*position)
    if not isinstance(hit, Pavement):
        raise NoRoute("missing_pavement")
    values = (hit.floor_z, hit.road_z, hit.grade, hit.clear_radius, hit.headroom)
    if any(
        isinstance(v, (bool, np.bool_))
        or not isinstance(v, (int, float, np.integer, np.floating))
        or not math.isfinite(v)
        for v in values
    ):
        raise NoRoute("invalid_pavement")
    if (
        abs(hit.floor_z - position[2]) > 0.375
        or abs(hit.floor_z - hit.road_z) > 0.145
        or not 0 <= hit.grade < 0.25
    ):
        raise NoRoute("unmatched_pavement")
    if hit.clear_radius < 1.55 or hit.headroom < 2:
        raise NoRoute("blocked_shoulder")
    return hit


def _survey(levels, xyz, pavement, covered):
    # A sub-sample seam can evade both phases. Require a separate interval
    # coverage decision for every chord, and direct measurements along it.
    points = xyz.tolist()
    xyz = xyz.round(5)
    exported = xyz.tolist()
    for a, b, c, d in zip(points, points[1:], exported, exported[1:]):
        if covered(tuple(a), tuple(b)) is not True:
            raise NoRoute("shoulder_gap")
        if (a != c or b != d) and covered(tuple(c), tuple(d)) is not True:
            raise NoRoute("shoulder_gap")
    s = lengths(xyz)
    q = np.unique(np.r_[s, np.arange(0.0, s[-1], 0.025)])
    samples = _at(xyz, s, q)
    road = _ground(levels, samples)
    if not np.all(np.isfinite(road)) or np.any(abs(np.diff(road)) > 0.35 + 0.28 * np.diff(q)):
        raise NoRoute("shoulder_surface")
    clearance = math.inf
    previous = None
    for i, position in enumerate(samples.tolist()):
        hit = _measure(pavement, position)
        if previous is not None and abs(hit.floor_z - previous) > 0.35 + 0.28 * (q[i] - q[i - 1]):
            raise NoRoute("shoulder_step")
        if abs(hit.floor_z - road[i]) > 0.375:
            raise NoRoute("unmatched_pavement")
        previous = hit.floor_z
        clearance = min(clearance, hit.clear_radius)
    return float(clearance), len(q)


def _origins(network, origin, yaw, radius, closed):
    native = tuple(h for h in network.levels(*origin[:2]) if math.isfinite(h))
    if not native or (len(origin) == 3 and not any(abs(h - origin[2]) < 0.85 for h in native)):
        raise NoRoute("unverified_entry")
    if len(origin) == 2 and max(native) - min(native) > 0.85:
        raise NoRoute("ambiguous_level")
    for p in network._access(origin, radius, yaw, True, closed=closed):
        edge = network.edges[p.edge]
        u, v, _ = edge.unit
        x, y = origin[0] - p.point[0], origin[1] - p.point[1]
        side = x * v - y * u
        # A new departure must already be on the right of this directed road.
        # An origin across the median requires a separate intersection decision.
        if (
            math.cos(yaw - edge.yaw) >= 0.44
            and abs(x * u + y * v) <= 2
            and -min(edge.road.offset - 0.85, 1.4) <= side <= 14
            and p.gap <= 14.2
            and any(abs(h - p.point[2]) < 0.85 for h in native)
        ):
            yield p, edge, side


# Search short, near-tangent cubic extensions. A vectorised batch belongs
# to one possible station. No hypothesis can change the underlying road.
_ARMS = tuple(
    product((0.0, -1.5, 1.5, -3.0, 3.0), (0.29, 0.32, 0.35, 0.37, 0.40), (0.27, 0.3, 0.33, 0.36))
)


def _curves(start, yaw, edge, side, path):
    xyz = path.xyz
    forward = _directions(xyz)
    axis = np.array(edge.unit[:2])
    right = axis[::-1] * [1, -1]
    ref = np.asarray(edge.point[:2])
    delta, incoming, outgoing = np.asarray(_ARMS).T
    headings = yaw + np.radians(delta)
    aim = np.column_stack((np.cos(headings), np.sin(headings)))
    choices = []
    for j in range(1, len(xyz) - 3):
        if path.along[j] > 32 or forward[j - 1] @ axis < 0.97:
            break
        if path.along[j] < 12 or forward[j] @ axis < 0.97:
            continue
        target = xyz[j]
        if np.max(abs((xyz[: j + 1, :2] - ref) @ right)) > 0.6:
            break
        span = math.dist(start[:2], target[:2])
        t = np.linspace(0.0, 1.0, 1 + math.ceil(span / 0.4))[None, :, None]
        a = start[:2] + span * incoming[:, None] * aim
        b = target[:2] - span * outgoing[:, None] * forward[j]
        curves = (
            (1 - t) ** 3 * start[:2]
            + 3 * t * (1 - t) ** 2 * a[:, None]
            + 3 * t**2 * (1 - t) * b[:, None]
            + t**3 * target[:2]
        )
        extra = np.broadcast_to(xyz[j + 1, :2], (len(curves), 1, 2))
        part = np.concatenate((curves, extra), axis=1)
        d = np.diff(part, axis=1)
        arc = np.diff(np.unwrap(np.arctan2(d[:, :, 1], d[:, :, 0]), axis=1), axis=1)
        chord = np.linalg.norm(part[:, 2:] - part[:, :-2], axis=2)
        curvature = np.max(2 * abs(np.sin(arc)) / np.maximum(chord, 1e-8), axis=1)
        degrees = np.degrees(np.arctan2(d[:, 0, 1], d[:, 0, 0]) - yaw)
        error = abs((degrees + 180) % 360 - 180)
        lateral = (curves - ref) @ right
        good = (
            (curvature <= 1 / 8.36)
            & (error < 4.95)
            & (np.max(abs(arc), axis=1) < math.radians(28))
            & (np.min(lateral, axis=1) >= 0.85 - edge.road.offset)
            & (np.max(lateral, axis=1) <= max(side, 0.0) + 0.75)
            & (np.min(d @ axis, axis=1) > 0)
        )
        valid = np.flatnonzero(good)
        if not len(valid):
            continue
        # Limit the more expensive evidence checks while retaining different
        # end stations and initial headings. Prefer low steering error.
        rank = error + 0.035 * span + 12 * curvature
        for i in valid[np.argsort(rank[valid])[:3]]:
            line = np.column_stack((curves[i], np.linspace(start[2], target[2], curves.shape[1])))
            choices.append((float(rank[i]), j, line))
    return sorted(choices, key=lambda item: item[0])


def _cap(path):
    # Limit the launch and let the same acceleration bound propagate out
    # of the low-speed segment. Existing braking and corner caps only drop.
    squared = (path.kmh / 3.6) ** 2
    opening = path.along <= 40
    squared[opening] = np.minimum(squared[opening], (16 / 3.6) ** 2)
    accel = 2 * 1.7 * path.along
    brake = 2 * 2.2 * path.along
    squared = np.minimum.accumulate(squared - accel) + accel
    squared = np.minimum.accumulate((squared + brake)[::-1])[::-1] - brake
    kmh = 3.6 * np.sqrt(squared.clip(0))
    kmh.flags.writeable = False
    return replace(path, kmh=kmh)


def _join(network, base, projection, edge, side, origin, yaw, cruise, pavement, covered, margin):
    levels = network.levels
    z = origin[2] if len(origin) == 3 else projection.point[2]
    start = np.array([*origin[:2], z])
    _measure(pavement, start.tolist())
    reason = None
    tested = 0
    for _, j, curve in _curves(start, yaw, edge, side, base.path):
        line = np.vstack((curve[:-1], base.path.xyz[j:]))
        merge = len(curve) - 1
        # Include the unchanged exit chord and additional road up to 27 m.
        stop = max(merge + 2, 1 + int(np.searchsorted(lengths(line[: merge + 40]), 27)))
        approach = line[:stop]
        if not _lateral_support(levels, approach.round(5), margin):
            reason = reason or NoRoute("narrow_shoulder")
            continue
        if tested >= 6:
            break
        tested += 1
        try:
            clearance, samples = _survey(levels, approach, pavement, covered)
            checked = profile(levels, line, cruise, step=0.1)
            if checked.problems:
                raise NoRoute(checked.problems[0].reason)
            issues = phase_problems(levels, line)
            if issues:
                raise NoRoute(issues[0].reason)
            if checked.along[-1] - checked.along[merge] < 120:
                k = int(np.searchsorted(checked.along, checked.along[-1] - 120))
                if not _lateral_support(levels, line[k:], 0.6):
                    raise NoRoute("narrow_stop")
            route = replace(base, path=_cap(checked), entry_gap_m=0.0, joined=True)
            route.legs()
            tangent = line[1, :2] - line[0, :2]
            error = abs(math.remainder(math.atan2(tangent[1], tangent[0]) - yaw, math.tau))
            return ShoulderPlan(
                route, projection.point, float(side), merge, math.degrees(error), clearance, samples
            )
        except NoRoute as ex:
            reason = reason or ex
    raise reason or NoRoute("no_shoulder_curve")


def shoulder_route(
    network,
    origin,
    destination,
    *,
    start_heading,
    pavement,
    covered,
    parking,
    stop_heading=None,
    cruise=33,
    departure_radius=14.2,
    arrival_radius=120,
    margin=0.35,
    blocked_roads=(),
    blocked_turns=(),
    max_attempts=6,
):
    """Plan a new trip from a stationary XY or XYZ and a measured bearing.

    pavement(x, y, z) must return a Pavement at the requested level or None.
    covered(a, b) must confirm continuous physical support along an entire XYZ
    chord. parking(x, y, z, degrees) must accept the stop on the final road.
    The two confirmation callbacks must return True explicitly. Bearings are
    in degrees counterclockwise from +X. The returned Route ends on the road.

    No lateral transfer from an old route, median crossing, moving obstacles,
    fresh pose confirmation or control release is inferred here.
    """
    a, b, yaw, _ = _trip(
        origin,
        destination,
        start_heading,
        stop_heading,
        departure_radius,
        arrival_radius,
        cruise,
        False,
    )
    if yaw is None or not all(callable(fn) for fn in (pavement, covered, parking)):
        raise ValueError("incomplete_shoulder_survey")
    if (
        type(margin) not in (int, float)
        or not 0.35 <= margin <= 1.5
        or type(max_attempts) is not int
        or not 1 <= max_attempts <= 16
    ):
        raise ValueError("invalid_shoulder_budget")
    roads = tuple(tuple(r) for r in blocked_roads)
    turns = tuple(tuple(t) for t in blocked_turns)
    closed, _ = _closures(network, roads, turns)
    reason = None
    remaining = max_attempts
    for projection, edge, side in _origins(network, a, yaw, departure_radius, closed):
        if remaining <= 0:
            break
        trace = []
        try:
            # Search on the projected lane. Entry is constructed separately
            # from the real origin. Never publish the projected start alone.
            base = replan(
                network,
                projection.point,
                b,
                start_heading=math.degrees(edge.yaw),
                stop_heading=stop_heading,
                departure_radius=0.01,
                arrival_radius=arrival_radius,
                cruise=cruise,
                blocked_roads=roads,
                blocked_turns=turns,
                max_attempts=remaining,
                trace=trace,
            )
            if base.roads[0] != edge.road:
                raise NoRoute("ambiguous_departure")
            stopped = fit_stop(
                network,
                base,
                b,
                parking=parking,
                arrival_radius=arrival_radius,
                stop_heading=stop_heading,
            )
            return _join(
                network, stopped, projection, edge, side, a, yaw, cruise, pavement, covered, margin
            )
        except NoRoute as ex:
            reason = reason or ex
        remaining -= max(1, len(trace))
    raise reason or NoRoute("no_shoulder_entry")
