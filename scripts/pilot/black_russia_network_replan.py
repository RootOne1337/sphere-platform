"""Bounded offline scooter replanning on the supplied directed road survey.

A search owns its hypotheses. Only explicit closures apply to every hypothesis.
Changing a hypothesis never supplies a surface or relaxes a geometric check.
"""

from __future__ import annotations

import math
from copy import copy
from dataclasses import dataclass, replace

import numpy as np

from .black_russia_network import Route, _angle, _point, _trip
from .black_russia_network_geometry import (
    NoRoute,
    Problem,
    _at,
    _checked,
    _directions,
    _ground,
    _groups,
    _runs,
    _shift,
    _turns,
    adjust,
    lane,
    lengths,
    merge,
    profile,
)


@dataclass(frozen=True)
class Attempt:
    """An evaluated directed chain. Indices refer to this network's edge list."""

    edges: tuple[int, ...]
    status: str
    affected_edges: tuple[int, ...] = ()
    affected_turns: tuple[tuple[int, int], ...] = ()
    surveyed: bool = False


class SeamSurvey:
    """Optional level query for independently surveyed pavement seams.

    Each of floor, seam and road takes XY and yields measurements in the form
    (height, (dz_dx, dz_dy)). A provider must intersect the actual triangles
    at that point. floor comes from collision geometry, seam from independently
    reviewed pavement materials and road from the original carriageway layer.
    clear(x, y, height, gradient, radius, headroom) must explicitly confirm
    obstacle and water clearance. Build this adapter before assigning it to
    network.levels. No map files or material identities are assumed here.
    """

    def __init__(self, network, *, floor, seam, road, clear):
        if isinstance(network.levels, SeamSurvey) or not all(
            map(callable, (floor, seam, road, clear))
        ):
            raise ValueError("incomplete_survey")
        self.network = network
        self.native = network.levels
        self.floor = floor
        self.seam = seam
        self.road = road
        self.clear = clear

    def plan(self, origin, destination, **options):
        """Keep a validated native solution. Try this survey only on failure.

        The attempt budget applies once per surface. A shallow view shares
        immutable graph data and keeps the caller's level query unchanged.
        """
        if self.network.levels is not self.native and self.network.levels is not self:
            raise ValueError("stale_survey")
        for key in ("blocked_roads", "blocked_turns"):
            if key in options:
                options[key] = tuple(tuple(item) for item in options[key])
        view = copy(self.network)
        view.levels = self.native
        previous = None
        try:
            previous = replan(view, origin, destination, **options)
        except NoRoute:
            pass
        if previous is not None and previous.ready:
            return previous
        view.levels = self
        trace = options.get("trace")
        start = len(trace) if trace is not None else 0
        try:
            result = replan(view, origin, destination, **options)
        except NoRoute:
            if previous is not None:
                return previous
            raise
        finally:
            if trace is not None:
                trace[start:] = [replace(row, surveyed=True) for row in trace[start:]]
        if result.ready or previous is None:
            return result
        return min((previous, result), key=_rank)

    @staticmethod
    def _planes(rows):
        for h, (dx, dy) in rows:
            if math.isfinite(h) and math.hypot(dx, dy) < 0.25:
                yield h, (dx, dy)

    def _anchor(self, x, y, z):
        if not any(abs(h - z) < 0.25 for h in self.native(x, y)):
            return False
        for h, _ in self._planes(self.floor(x, y)):
            if abs(h - z) <= 0.145 and any(
                abs(u - z) <= 0.145 and abs(h - u) <= 0.145
                for u, _ in self._planes(self.road(x, y))
            ):
                return True
        return False

    def _bracketed(self, x, y, z, gradient):
        # Both witnesses must lie along the same surveyed direction. Neither
        # can use another seam as evidence, including one on another floor.
        cx, cy = math.floor(x / 32), math.floor(y / 32)
        ids = set()
        for i in range(cx - 1, cx + 2):
            for j in range(cy - 1, cy + 2):
                ids.update(self.network.cells.get((i, j), ()))
        for index in sorted(ids):
            edge = self.network.edges[index]
            a, b, c = self.network.vertices[edge.road.source]
            u, v, w = edge.unit
            s = (x - a) * u + (y - b) * v
            lateral = (x - a) * v - (y - b) * u
            if not (
                -1.5 <= s <= edge.length + 1.5
                and 0.85 <= lateral <= 8
                and abs(c + s * w - z) < 0.85
            ):
                continue
            rise = u * gradient[0] + v * gradient[1]
            if all(
                any(
                    self._anchor(x + d * sign * u, y + d * sign * v, z + d * sign * rise)
                    for d in (1.35, 1.05, 0.75)
                )
                for sign in (-1, 1)
            ):
                return True
        return False

    def __call__(self, x, y):
        native = tuple(self.native(x, y))
        if native:
            return native
        marks = tuple(self._planes(self.seam(x, y)))
        if not marks:
            return ()
        result = []
        for z, gradient in self._planes(self.floor(x, y)):
            if not any(abs(h - z) <= 0.145 and math.dist(gradient, g) <= 0.12 for h, g in marks):
                continue
            if not self._bracketed(x, y, z, gradient):
                continue
            if self.clear(x, y, z, gradient, 1.5, 2.0) is True:
                result.append(z)
        if not result or max(result) - min(result) > 0.08:
            return ()
        # Always return an actual measured height, never an interpolation
        # between the anchors or a prediction from the road reference.
        return (result[0],)


def phase_problems(levels, xyz):
    """Audit the five-decimal export at 10 cm, including a half-step phase.

    The first grid matches RoadNetwork.for_export. The two fixed-pitch grids
    also check actual height discontinuities. Always include both endpoints.
    """
    p = np.round(xyz, 5)
    s = lengths(p)
    total = s[-1]
    if not 4 <= total <= 30000 or np.min(np.diff(s)) <= 0:
        raise NoRoute("ride_length")
    issues = []
    for grid in (
        np.linspace(0.0, total, 1 + math.ceil(total / 0.1)),
        np.r_[np.arange(0.0, total, 0.1), total],
        np.r_[0.0, np.arange(0.05, total, 0.1), total],
    ):
        ground = _ground(levels, _at(p, s, grid))
        for lo, hi in _runs(~np.isfinite(ground)):
            issues.append(
                Problem(
                    "phase_surface",
                    float(grid[max(0, lo - 1)]),
                    float(grid[min(len(grid) - 1, hi)]),
                )
            )
        for lo, hi in _runs(abs(np.diff(ground)) > 0.35 + 0.28 * np.diff(grid)):
            issues.append(Problem("phase_step", float(grid[lo]), float(grid[hi])))
    return tuple(sorted(set(issues), key=lambda p: p.start_m))


def _closures(network, blocked_roads, blocked_turns):
    def index(src, dst):
        for i in network.outgoing.get(src, ()):
            if network.edges[i].road.target == dst:
                return i
        raise ValueError("unknown_road")

    roads = frozenset(index(a, b) for a, b in blocked_roads)
    turns = frozenset((index(a, b), index(b, c)) for a, b, c in blocked_turns)
    return roads, turns


def _heading(line, start, heading):
    if heading is None:
        return True
    p, q = line[:2] if start else line[-2:]
    angle = math.atan2(q[1] - p[1], q[0] - p[0]) - heading
    return math.cos(angle) >= (0.97 if start else math.cos(math.radians(35)))


def _windows(base, path):
    # Locate problems by position. A cubic merge changes the arc-length origin.
    mask = np.zeros(len(base), dtype=bool)
    for problem in path.problems:
        a, b = np.searchsorted(path.along, [problem.start_m, problem.end_m])
        a = min(len(path.xyz) - 1, max(0, a - 1))
        b = min(len(path.xyz) - 1, b)
        i, j = (int(np.argmin(np.sum((base - pos) ** 2, axis=1))) for pos in path.xyz[[a, b]])
        mask[max(0, min(i, j) - 1) : max(i, j) + 2] = True
    yield from _groups(mask, 90)


def _refine(levels, base, line, points, path):
    """Retry local grazes from the pristine lane, never stacking two deviations."""
    out = line.copy()
    for a, b in _windows(base, path):
        if b - a > 200:
            continue
        lo, hi = max(0, a - 55), min(len(base), b + 55)
        # Replacing a subrange must not splice into an existing lane change.
        if (lo and not np.array_equal(line[lo], base[lo])) or (
            hi < len(base) and not np.array_equal(line[hi - 1], base[hi - 1])
        ):
            continue
        out[lo:hi] = adjust(
            levels, base[lo:hi], points, dense=True, blocked=np.arange(a - lo, b - lo)
        )
    return out


def _inside(points, section):
    """Keep local moves on the right of an aligned, same-height reference."""
    refs = np.asarray(points)
    d = np.diff(refs, axis=0)
    # Discard far reference segments before computing the local projections.
    nearby = np.all(
        (np.maximum(refs[:-1], refs[1:]) >= section.min(axis=0) - [9, 9, 1])
        & (np.minimum(refs[:-1], refs[1:]) <= section.max(axis=0) + [9, 9, 1]),
        axis=1,
    )
    if not nearby.any() or nearby.sum() > 512:
        return False
    d = d[nearby]
    s = np.linalg.norm(d[:, :2], axis=1)
    u = d[:, :2] / s[:, None]
    right = u[:, ::-1] * [1, -1]
    rel = section[:, None, :] - refs[:-1][nearby]
    along = np.clip(np.sum(rel[:, :, :2] * u, axis=2) / s, 0, 1)
    error = rel - along[:, :, None] * d
    dist = np.linalg.norm(error, axis=2)
    tangent = np.gradient(section[:, :2], axis=0)
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    dist[(tangent @ u.T < 0.44) | (abs(error[:, :, 2]) >= 0.85)] = np.inf
    idx = np.argmin(dist, axis=1)
    rows = np.arange(len(section))
    width = np.sum(error[rows, idx, :2] * right[idx], axis=1)
    return bool(np.all((width >= 0.85) & (width <= 8) & np.isfinite(dist[rows, idx])))


def _relieve(levels, line, points, path, cruise):
    """Expand a tight fillet outwards or clear a small measured grazing error."""
    vec = np.gradient(line[:, :2], axis=0)
    right = (vec / np.linalg.norm(vec, axis=1)[:, None])[:, ::-1] * [1, -1]
    angles = _turns(_directions(line))
    out = line.copy()
    occupied = np.zeros(len(line), dtype=bool)
    for problem in path.problems[:12]:
        tight = problem.reason == "tight_turn"
        if not tight and (
            problem.reason not in ("missing_surface", "phase_surface")
            or problem.end_m - problem.start_m > 2
        ):
            continue
        k = min(
            len(path.xyz) - 1,
            int(np.searchsorted(path.along, 0.5 * (problem.start_m + problem.end_m))),
        )
        at = int(np.argmin(np.sum((line - path.xyz[k]) ** 2, axis=1)))
        if min(at, len(line) - 1 - at) < 18:
            continue
        if tight:
            delta = np.sign(angles[at - 1]) * np.array([0.15, 0.35, 0.55, 0.75, 1.0, 1.35])
            pad = 5
        else:
            delta = (s * d for d in (0.07, 0.18, 0.38, 0.57, 0.95) for s in (-1, 1))
            pad = 2
        for d in delta:
            proposal = _shift(levels, line, right, at - pad, at + pad + 1, d, True)
            if proposal is None:
                continue
            lo, hi, piece = proposal
            if occupied[lo:hi].any() or not _inside(points, piece):
                continue
            if profile(levels, piece, cruise, step=0.1).problems:
                continue
            out[lo:hi] = piece
            occupied[lo:hi] = True
            break
    return out


def _fit(levels, base, points, offset, origin, goal, yaw, finish, cruise, roads):
    line = adjust(levels, base, points)
    first = None
    refined = relieved = False
    for attempt in range(4):
        joined = merge(levels, line, origin, yaw, offset)
        xyz = line if joined is None else joined
        if not _heading(xyz, False, finish):
            if first is not None:
                break
            raise NoRoute("arrival_heading", position=tuple(line[-1]))
        valid_join = (
            joined is not None
            and _heading(xyz, True, yaw)
            and any(
                abs(h - xyz[0, 2]) < 0.85 and (len(origin) == 2 or abs(h - origin[2]) < 0.85)
                for h in levels(*origin[:2])
            )
        )
        if first is not None and first.joined and not valid_join:
            break
        checked = profile(levels, xyz, cruise)
        coarse = bool(checked.problems)
        if valid_join and not coarse:
            checked = profile(levels, xyz, cruise, step=0.1)
            if not checked.problems:
                checked = replace(checked, problems=phase_problems(levels, xyz))
        candidate = Route(
            roads,
            checked,
            math.dist(origin[:2], xyz[0, :2]),
            math.dist(goal[:2], xyz[-1, :2]),
            valid_join,
        )
        if not checked.problems:
            return candidate
        if first is None or len(checked.problems) < len(first.path.problems):
            first = candidate
        if attempt == 3 or not valid_join:
            break
        if any(
            p.reason not in ("missing_surface", "phase_surface", "tight_turn")
            for p in checked.problems
        ):
            break
        # A dense refit starts on the pristine geometry. At most one local
        # relief is allowed per fit. Reprofile the full line after a change.
        if not refined and not coarse:
            trial = (
                adjust(levels, base, points, dense=True)
                if any(p.reason == "missing_surface" for p in checked.problems)
                else _refine(levels, base, line, points, checked)
            )
            refined = True
            if not np.array_equal(trial, line):
                line = trial
                relieved = False
                continue
        if relieved:
            break
        trial = _relieve(levels, line, points, checked, cruise)
        if np.array_equal(trial, line):
            break
        line = trial
        relieved = True
    return first


def _wide_lane(levels, points, widths, first, last):
    """Test a full lane change when a short wide offset straddles a divider.

    Offsets at adjacent short edges can alternate between two parallel lanes.
    Their average can land in the median. Find a run of missing *middle*
    samples, then require a supported outer lane and both crossover tapers.
    """
    s = lengths(np.asarray(points))
    hints = np.flatnonzero(
        (widths >= 5.75)
        & (np.diff(s) <= 45)
        & (np.r_[8, widths[:-1]] < 4.3)
        & (np.r_[widths[1:], 8] < 4.3)
    )
    if not len(hints):
        return None
    nominal = widths.copy()
    for i in hints:
        nearby = (s[:-1] < s[i + 1] + 50) & (s[1:] > s[i] - 50)
        # Rebuild a through-lane tangent, preserving unrelated bends and
        # the two original access edges. A hint alone proves no clearance.
        nearby[0] = nearby[-1] = False
        nominal[nearby] = 2.48
    try:
        base = lane(points, nominal, first, last)
    except NoRoute:
        return None
    vec = np.gradient(base[:, :2], axis=0)
    right = (vec / np.linalg.norm(vec, axis=1)[:, None])[:, ::-1] * [1, -1]
    out = base.copy()
    used = np.zeros(len(base), dtype=bool)
    for i in hints:
        center = (np.asarray(points[i]) + points[i + 1]) * 0.5
        at = int(np.argmin(np.sum((base - center) ** 2, axis=1)))
        if used[at]:
            continue
        lo, hi = max(0, at - 70), min(len(base), at + 71)
        middle = base[lo:hi].copy()
        middle[:, :2] += right[lo:hi] * 2.2
        gaps = list(_groups(~_checked(levels, middle), 4))
        choices = [(a + lo, b + lo) for a, b in gaps if a + lo - 6 <= at <= b + lo + 6]
        if not choices:
            return None
        a, b = min(choices, key=lambda p: abs(at - 0.5 * sum(p)))
        if b - a > 90:
            return None
        for delta in (4.35, 4.7, 5.1, 3.8):
            moved = _shift(levels, base, right, a, b, delta, True)
            if moved is None:
                continue
            start, end, section = moved
            if used[start:end].any() or not _inside(points, section):
                continue
            out[start:end] = section
            used[start:end] = True
            break
        else:
            return None
    return out


def _candidate(network, ids, start, end, origin, goal, yaw, finish, cruise):
    roads = tuple(network.edges[i].road for i in ids)
    points = [network.vertices[roads[0].source], *(network.vertices[r.target] for r in roads)]
    widths = np.array([r.offset for r in roads], float)
    base = _wide_lane(network.levels, points, widths, start.point, end.point)
    if base is None:
        base = lane(points, widths, start.point, end.point)
    return _fit(network.levels, base, points, widths[0], origin, goal, yaw, finish, cruise, roads)


def _fault(network, ids, xyz, reason):
    """Blame a turn locally, retaining both directed roads at other junctions."""
    if len(ids) == 1:
        return ids[0]
    edges = [network.edges[i] for i in ids]

    def distance(k):
        edge = edges[k]
        t = sum((x - y) * d for x, y, d in zip(xyz[:2], edge.point, edge.unit))
        return math.dist(edge.at(min(edge.length, max(0, t))), xyz)

    pos = min(range(len(ids)), key=distance)

    def junction(k):
        return math.dist(xyz, network.vertices[edges[k].road.target])

    nearby = range(max(0, pos - 2), min(len(ids) - 1, pos + 2))

    def merit(k):
        bend = abs(math.remainder(edges[k + 1].yaw - edges[k].yaw, math.tau))
        return junction(k) - min(8, 4 * bend)

    cross = min(nearby, key=merit)
    angle = abs(math.remainder(edges[cross + 1].yaw - edges[cross].yaw, math.tau))
    if reason in ("tight_turn", "lane_fold") or (
        junction(cross) <= 10 and angle > math.radians(20)
    ):
        return ids[cross], ids[cross + 1]
    return ids[pos]


def _diagnose(network, ids, path):
    # Cap diagnostics in a badly fragmented survey. Every issue still invalidates
    # the path, including intervals beyond this search-guidance budget.
    faults = []
    for p in path.problems[:32]:
        at = min(len(path.xyz) - 1, int(np.searchsorted(path.along, (p.start_m + p.end_m) * 0.5)))
        faults.append(_fault(network, ids, path.xyz[at], p.reason))
    return list(dict.fromkeys(faults))


@dataclass(frozen=True)
class _Hypothesis:
    roads: frozenset
    turns: frozenset
    starts: frozenset = frozenset()
    stops: frozenset = frozenset()

    def avoid(self, faults):
        return replace(
            self,
            roads=self.roads.union(f for f in faults if isinstance(f, int)),
            turns=self.turns.union(f for f in faults if isinstance(f, tuple)),
        )


def _options(state, ids, status, faults):
    # Start and terminal access are decisions separate from using a road in transit.
    if status == "unverified_entry":
        yield replace(state, starts=state.starts | {ids[0]})
        if len(ids) > 1:
            yield state.avoid([ids[:2]])
    elif status == "arrival_heading":
        if len(ids) > 1:
            yield state.avoid([ids[-2:]])
        yield replace(state, stops=state.stops | {ids[-1]})
    elif faults:
        yield state.avoid(faults)
        # A bad transition and an unavoidable trunk sometimes overlap.
        # Keep a branch excluding only the transition or the first local issue.
        if len(faults) > 1:
            yield state.avoid(faults[:1])
            turns = [f for f in faults if isinstance(f, tuple)]
            if turns:
                yield state.avoid(turns)
    else:
        yield replace(state, starts=state.starts | {ids[0]})


def _rank(route):
    return len(route.path.problems), not route.joined, route.entry_gap_m, route.transfer_m


def replan(
    network,
    origin,
    destination,
    *,
    start_heading=None,
    stop_heading=None,
    departure_radius=35,
    arrival_radius=120,
    cruise=33,
    blocked_roads=(),
    blocked_turns=(),
    max_attempts=6,
    review=False,
    trace=None,
):
    """Search distinct directed candidates and check the rounded export.

    blocked_roads contains (source, target), blocked_turns (source, via, target).
    Use the original survey node keys. An optional list trace receives one
    Attempt per distinct geometric candidate. Bounds also apply to failed A*
    lookups. A review-only result cannot be split into rideable legs.
    """
    a, b, yaw, finish = _trip(
        origin,
        destination,
        start_heading,
        stop_heading,
        departure_radius,
        arrival_radius,
        cruise,
        review,
    )
    if (
        type(max_attempts) is not int
        or not 1 <= max_attempts <= 16
        or (trace is not None and not isinstance(trace, list))
    ):
        raise ValueError("invalid_search_budget")
    initial = _Hypothesis(*_closures(network, blocked_roads, blocked_turns))
    starts = network._access(a, departure_radius, yaw, True, closed=initial.roads)
    stops = network._access(b, arrival_radius, finish, False, closed=initial.roads)
    origin_levels = tuple(network.levels(*a[:2]))
    reachable = [
        p
        for p in starts
        if p.gap <= 14.2 and any(abs(h - p.point[2]) < 0.85 for h in origin_levels)
    ]
    if not reachable and not review:
        raise NoRoute("unverified_entry")

    # A deduplicated, bounded depth-first frontier. More focused alternatives
    # are kept if excluding all the reported defects disconnects the query.
    todo = [initial]
    states = {initial}
    seen = set()
    best = None
    error = None
    for _ in range(3 * max_attempts):
        if not todo or len(seen) >= max_attempts:
            break
        state = todo.pop()
        begin = [p for p in (reachable or starts) if p.edge not in state.starts]
        end = [p for p in stops if p.edge not in state.stops]
        if not begin or not end:
            continue
        try:
            chain, entry, exit_at = network._search(
                begin, end, b, state.roads, banned_turns=state.turns
            )
        except NoRoute as exc:
            error = error or exc
            continue
        ids = tuple(chain)
        if ids in seen:
            continue
        seen.add(ids)
        try:
            candidate = _candidate(network, ids, entry, exit_at, a, b, yaw, finish, cruise)
        except NoRoute as exc:
            error = error or exc
            status = str(exc)
            faults = (
                [_fault(network, ids, exc.position, status)] if exc.position is not None else []
            )
        else:
            issues = candidate.path.problems
            if candidate.ready:
                status = "ready"
            elif reachable and not candidate.joined:
                status = "unverified_entry"
            else:
                status = issues[0].reason if issues else "unverified_entry"
            faults = _diagnose(network, ids, candidate.path)

            if best is None or _rank(candidate) < _rank(best):
                best = candidate
        if trace is not None:
            trace.append(
                Attempt(
                    ids,
                    status,
                    tuple(i for i in faults if isinstance(i, int)),
                    tuple(i for i in faults if isinstance(i, tuple)),
                )
            )
        if status == "ready":
            return candidate
        if status == "unverified_entry" and not reachable:
            break
        for option in reversed(list(_options(state, ids, status, faults))):
            if option not in states:
                states.add(option)
                todo.append(option)
    if best is None:
        raise error or NoRoute("disconnected")
    if review:
        if not best.path.problems:
            checked = profile(network.levels, best.path.xyz, cruise, step=0.1)
            if not checked.problems:
                checked = replace(checked, problems=phase_problems(network.levels, checked.xyz))
            best = replace(best, path=checked)
        return best
    raise NoRoute(best.path.problems[0].reason if best.path.problems else "unverified_entry")


def _lateral_support(levels, xyz, margin):
    """Sample a strip across the final approach in the height of the riding line."""
    s = lengths(xyz)
    at = np.linspace(0, s[-1], 1 + math.ceil(s[-1] / 0.25))
    sample = _at(xyz, s, at)
    vec = np.gradient(sample[:, :2], axis=0)
    right = (vec / np.linalg.norm(vec, axis=1)[:, None])[:, ::-1] * [1, -1]
    center = _ground(levels, sample)
    if not np.all(np.isfinite(center)):
        return False
    for side in (-1, 1):
        previous = center
        steps = math.ceil(margin / 0.2)
        for k in range(1, steps + 1):
            band = sample.copy()
            band[:, :2] += right * (side * k * margin / steps)
            floor = _ground(levels, band)
            if not np.all(abs(floor - previous) <= 0.35 + 0.28 * margin / steps):
                return False
            previous = floor
    return True


def fit_stop(
    network,
    route,
    destination,
    *,
    parking,
    arrival_radius=120,
    stop_heading=None,
    margin=0.6,
    lookback=120,
):
    """Refine the stop on the last directed road of a ready route on this network.

    parking(x, y, z, heading_deg) must independently confirm that the actual
    endpoint is usable. The strip check is residual map support, not a physical
    obstacle measurement. The caller still needs to verify any onward walk.
    """
    goal = _point(destination)
    heading = _angle(stop_heading)
    if not callable(parking) or any(
        type(n) not in (int, float) or not a <= n <= b
        for n, a, b in ((arrival_radius, 0.01, 300), (margin, 0.2, 1.5), (lookback, 15, 160))
    ):
        raise ValueError("invalid_stop_budget")
    if not route.ready:
        raise NoRoute("requires_review")
    xyz = route.path.xyz
    s = route.path.along
    roads = route.roads
    points = [network.vertices[roads[0].source], *(network.vertices[r.target] for r in roads)]
    last = roads[-1]
    idx = next(
        (i for i in network.outgoing.get(last.source, ()) if network.edges[i].road == last), None
    )
    if idx is None:
        raise ValueError("unknown_road")
    edge = network.edges[idx]
    u, v, w = edge.unit
    a, b, c = points[-2]
    # Keep the merge and all earlier bends unchanged. Recheck all phases on
    # the complete route, since trimming changes global export sample positions.
    vec = np.gradient(xyz[:, :2], axis=0)
    right = (vec / np.linalg.norm(vec, axis=1)[:, None])[:, ::-1] * [1, -1]
    seen = set()
    for trim in (0, 3, 5, 8, 11, 14):
        end = int(np.searchsorted(s, s[-1] - trim, side="right"))
        if end in seen or end < 3:
            continue
        seen.add(end)
        lo = int(np.searchsorted(s, s[end - 1] - lookback))
        begin = max(0, int(np.searchsorted(s, s[lo] - 24)) - 1)
        for shift in (0, -0.35, 0.35, -0.65, 0.65, -0.95, 0.95, -1.15, 1.15, -1.35, 1.35):
            line = xyz[:end].copy()
            if shift:
                if s[begin] < 40:
                    continue
                t = np.clip((s[begin:end] - s[begin]) / (s[lo] - s[begin]), 0.0, 1.0)
                line[begin:, :2] += (
                    right[begin:end] * (0.5 * shift * (1 - np.cos(math.pi * t)))[:, None]
                )
                if not _inside(points, line[begin:]):
                    continue
            x, y, z = line[-1]
            along = (x - a) * u + (y - b) * v
            lateral = (x - a) * v - (y - b) * u
            gap = math.dist(goal[:2], line[-1, :2])
            if not (
                0.15 <= along <= edge.length + 0.01
                and 0.85 <= lateral <= 8
                and abs(z - c - along * w) < 0.85
                and gap <= arrival_radius
            ):
                continue
            if len(goal) == 3 and abs(goal[2] - z) > 0.85:
                continue
            if not _heading(line, False, edge.yaw) or not _heading(line, False, heading):
                continue
            angle = math.degrees(math.atan2(y - line[-2, 1], x - line[-2, 0]))
            if parking(x, y, z, angle) is not True:
                continue
            if not _lateral_support(network.levels, line[lo:], margin):
                continue
            checked = profile(network.levels, line, float(route.path.kmh.max()), step=0.1)
            if checked.problems or phase_problems(network.levels, line):
                continue
            return replace(route, path=checked, transfer_m=gap)
    raise NoRoute("no_verified_stop")
