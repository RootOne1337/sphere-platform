"""Offline directed scooter routes from a local survey. No game assets or device I/O.

The caller supplies XYZ road vertices, directed links and a surface query. A trip
ends at a road projection. Any transfer to the requested point is explicit and
is never returned as part of the scooter polyline.
"""

from __future__ import annotations

import heapq
import math
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import count
from typing import Hashable

import numpy as np

from .black_russia_network_geometry import (
    NoRoute,
    Profile,
    adjust,
    export_gaps,
    lane,
    merge,
    profile,
)


def _point(values, dims=(2, 3)):
    if (
        not isinstance(values, (list, tuple, np.ndarray))
        or (isinstance(values, np.ndarray) and values.ndim != 1)
        or len(values) not in dims
    ):
        raise ValueError("invalid_coordinates")
    if any(
        isinstance(v, (bool, np.bool_))
        or not isinstance(v, (int, float, np.integer, np.floating))
        or not math.isfinite(v)
        or abs(v) > 3500
        for v in values
    ):
        raise ValueError("invalid_coordinates")
    return tuple(map(float, values))


def _angle(degrees):
    if degrees is None:
        return None
    if (
        isinstance(degrees, bool)
        or not isinstance(degrees, (float, int))
        or not math.isfinite(degrees)
    ):
        raise ValueError("invalid_heading")
    return math.radians(degrees % 360)


def _trip(
    origin,
    destination,
    start_heading,
    stop_heading,
    departure_radius,
    arrival_radius,
    cruise,
    review,
):
    a, b = _point(origin), _point(destination)
    yaw, finish = _angle(start_heading), _angle(stop_heading)
    if not (
        all(type(value) in (int, float) for value in (departure_radius, arrival_radius, cruise))
        and 0 < departure_radius <= 80
        and 0 < arrival_radius <= 300
        and 16 <= cruise <= 36
        and type(review) is bool
    ):
        raise ValueError("invalid_budget")
    if math.dist(a[:2], b[:2]) < 4:
        raise NoRoute("ride_length")
    return a, b, yaw, finish


@dataclass(frozen=True)
class Road:
    source: Hashable
    target: Hashable
    offset: float = 2.48
    supplemental: bool = False


@dataclass(frozen=True)
class _Edge:
    road: Road
    point: tuple[float, float, float]
    unit: tuple[float, float, float]
    length: float
    yaw: float
    rate: float

    def at(self, s):
        return tuple(v + s * d for v, d in zip(self.point, self.unit))


@dataclass(frozen=True)
class _Access:
    edge: int
    along: float
    point: tuple[float, float, float]
    gap: float
    cost: float


@dataclass(frozen=True)
class Route:
    roads: tuple[Road, ...]
    path: Profile
    entry_gap_m: float
    transfer_m: float
    joined: bool

    @property
    def ready(self):
        return self.joined and self.entry_gap_m <= 0.05 and not self.path.problems

    def legs(self):
        """Return reviewable 2D legs within Course budgets. No automatic chaining."""
        if not self.ready:
            raise NoRoute("requires_review")
        s = self.path.along
        start = 0
        out = []
        while start < len(s) - 1:
            stop = min(start + 2047, int(np.searchsorted(s, s[start] + 1000, side="right") - 1))
            if stop < len(s) - 1:
                # Reserve a useful final leg. Prefer a straight stretch for the hand-off.
                stop = min(stop, int(np.searchsorted(s, s[-1] - 20)) - 1)
                indices = np.arange(max(start + 1, stop - 90), stop + 1)
                if not len(indices):
                    raise NoRoute("leg_length")
                bend = self.path.curvature
                stop = int(min(indices, key=lambda i: (max(bend[i - 10 : i + 11]), -i)))
            if s[stop] - s[start] < 4:
                raise NoRoute("leg_length")
            out.append(self.path.xyz[start : stop + 1, :2].tolist())
            start = stop
        return out


class RoadNetwork:
    """State includes the incoming directed road so turning rules survive a merge."""

    def __init__(self, vertices, roads, levels):
        if not callable(levels):
            raise ValueError("surface_required")
        self.levels = levels
        self.vertices = {key: _point(value, (3,)) for key, value in vertices.items()}
        self.edges = []
        self.outgoing = defaultdict(list)
        self.cells = defaultdict(list)
        seen = set()
        for road in roads:
            a, b = road.source, road.target
            if (a, b) in seen or a not in self.vertices or b not in self.vertices:
                raise ValueError("invalid_link")
            seen.add((a, b))
            p, q = self.vertices[a], self.vertices[b]
            width = road.offset
            length = math.dist(p[:2], q[:2])
            if not (
                1 <= length <= 165
                and abs(p[2] - q[2]) <= 0.25 * length
                and type(width) in (int, float)
                and 1 <= width <= 8
                and type(road.supplemental) is bool
            ):
                raise ValueError("invalid_geometry")
            u = tuple((y - x) / length for x, y in zip(p, q))
            point = (p[0] + width * u[1], p[1] - width * u[0], p[2])
            at = len(self.edges)
            rate = 1 + 0.12 * road.supplemental + 0.08 * abs(width - 2.48)
            edge = _Edge(road, point, u, length, math.atan2(u[1], u[0]), rate)
            self.edges.append(edge)
            self.outgoing[a].append(at)
            end = edge.at(length)
            for x in range(
                math.floor(min(point[0], end[0]) / 32), math.floor(max(point[0], end[0]) / 32) + 1
            ):
                for y in range(
                    math.floor(min(point[1], end[1]) / 32),
                    math.floor(max(point[1], end[1]) / 32) + 1,
                ):
                    self.cells[x, y].append(at)
        if not self.edges:
            raise NoRoute("empty_network")

    @classmethod
    def survey(cls, vertices, forward, levels, *, surveyed=(), offsets=None):
        """Recover missing directed links only from a supplied forward adjacency.

        Sample a right offset along the actual edge and at the correct height.
        Prior surveyed links can also enter the search, but every resulting
        smoothed line is subject to the same independent metre-spaced check.
        """
        points = {k: _point(p, (3,)) for k, p in vertices.items()}
        known = set(surveyed)
        options = offsets or {}
        roads = []
        for a, b in forward:
            if a not in points or b not in points:
                continue
            p, q = points[a], points[b]
            length = math.dist(p[:2], q[:2])
            if not 1 <= length <= 165 or abs(p[2] - q[2]) > 0.25 * length:
                continue
            dx, dy, dz = (v - u for u, v in zip(p, q))
            samples = math.ceil(length / 2)
            widths = dict.fromkeys((2.48, 1.92, 1.45, 3.35, 4.30, 1.15, *options.get((a, b), ())))
            for width in widths:
                if type(width) not in (int, float) or not 1 <= width <= 8:
                    raise ValueError("invalid_offset")
                x = p[0] + width * dy / length
                y = p[1] - width * dx / length

                def has(t):
                    return any(
                        abs(h - (p[2] + t * dz)) < 0.85 for h in levels(x + t * dx, y + t * dy)
                    )

                if has(0.5) and all(has((j + 0.5) / samples) for j in range(samples)):
                    roads.append(Road(a, b, width, (a, b) not in known))
                    break
            else:
                if (a, b) in known:
                    roads.append(Road(a, b, next(iter(options.get((a, b), ())), 2.48), True))
        return cls(points, roads, levels)

    def _access(self, point, radius, heading, depart, *, closed=()):
        x, y = point[:2]
        nearby = set()
        for i in range(math.floor((x - radius) / 32), math.floor((x + radius) / 32) + 1):
            for j in range(math.floor((y - radius) / 32), math.floor((y + radius) / 32) + 1):
                nearby.update(self.cells.get((i, j), ()))
        picks = []
        for i in sorted(nearby):
            if i in closed:
                continue
            edge = self.edges[i]
            a, b, _ = edge.point
            dx, dy, _ = edge.unit
            s = max(0.0, min(edge.length, (x - a) * dx + (y - b) * dy))
            p = edge.at(s)
            gap = math.dist((x, y), p[:2])
            if gap > radius or (len(point) == 3 and abs(point[2] - p[2]) > 0.85):
                continue
            if abs(s - (edge.length if depart else 0)) < 0.15:
                continue
            angle = 0 if heading is None else abs(math.remainder(heading - edge.yaw, math.tau))
            if angle > math.radians(120 if depart else 35):
                continue
            cost = gap * (4 if depart else 6) + angle * 10
            if not any(abs(h - p[2]) < 0.85 for h in self.levels(*p[:2])):
                continue
            picks.append(_Access(i, s, p, gap, cost))
        if not picks:
            raise NoRoute("no_departure" if depart else "no_arrival")
        closest = min(picks, key=lambda a: a.gap)
        if len(point) == 2 and any(
            t.gap < closest.gap + 1.5 and abs(t.point[2] - closest.point[2]) > 2 for t in picks
        ):
            raise NoRoute("ambiguous_level")
        band = 7 if depart else radius
        return sorted(
            (t for t in picks if t.gap <= closest.gap + band), key=lambda a: (a.cost, a.edge)
        )[: (20 if depart else 512)]

    def _search(self, starts, ends, goal, excluded, *, banned_turns=()):
        """A* over directed edges, including partial costs on the first and last edge."""
        finish = {row.edge: row for row in ends}
        queue = []
        serial = count()
        back = {}
        costs = {}
        best = math.inf
        result = None

        def offer(i, cost, prev, start, along):
            nonlocal best, result
            edge = self.edges[i]
            end = finish.get(i)
            if end and end.along >= along and (prev is not None or end.along - along >= 4):
                score = cost + (end.along - along) * edge.rate + end.cost
                if score < best:
                    best = score
                    chain = [i]
                    parent = prev
                    while parent is not None:
                        chain.append(parent)
                        parent = back[parent]
                    result = (chain[::-1], start, end)
            value = cost + (edge.length - along) * edge.rate
            if value >= costs.get(i, math.inf):
                return
            # The right offset can lie up to 8 m closer to the goal than its reference.
            lower = max(0, math.dist(self.vertices[edge.road.target][:2], goal[:2]) - 8)
            if value + lower >= best:
                return
            costs[i] = value
            back[i] = prev
            heapq.heappush(queue, (value + lower, next(serial), value, i, start))

        for start in starts:
            if start.edge not in excluded:
                offer(start.edge, start.cost, None, start, start.along)
        while queue:
            estimate, _, value, i, start = heapq.heappop(queue)
            if estimate >= best:
                break
            if value != costs[i]:
                continue
            edge = self.edges[i]
            for j in self.outgoing.get(edge.road.target, ()):
                out = self.edges[j]
                if j in excluded or out.road.target == edge.road.source or (i, j) in banned_turns:
                    continue
                turn = abs(math.remainder(out.yaw - edge.yaw, math.tau))
                if turn > math.radians(130):
                    continue
                cost = value + 3.0 * turn * turn + abs(edge.road.offset - out.road.offset) * 2
                offer(j, cost, i, start, 0)
        if result is None:
            raise NoRoute("disconnected")
        return result

    def for_export(self, route):
        """Check a five-decimal export on a grid independent of vertex spacing.

        Use only a ready result of plan() from this same network. A chord can
        graze a mesh corner that a differently phased grid would miss.
        """
        if not route.ready:
            raise NoRoute("requires_review")
        xyz = route.path.xyz
        gaps = export_gaps(self.levels, xyz)
        if not len(gaps):
            return route
        refs = [
            self.vertices[route.roads[0].source],
            *(self.vertices[r.target] for r in route.roads),
        ]
        revised = adjust(self.levels, xyz, refs, dense=True, blocked=gaps)
        if not np.array_equal(revised[[0, 1, -2, -1]], xyz[[0, 1, -2, -1]]):
            raise NoRoute("export_heading")
        path = profile(self.levels, revised, float(max(route.path.kmh)), step=0.1)
        if path.problems or len(export_gaps(self.levels, path.xyz)):
            raise NoRoute("export_geometry")
        return replace(route, path=path)

    def plan(
        self,
        origin,
        destination,
        *,
        start_heading=None,
        stop_heading=None,
        departure_radius=35,
        arrival_radius=120,
        cruise=33,
        review=False,
    ):
        """Plan a ride between XY or XYZ points. Headings are degrees CCW from +X.

        With review=True, an incomplete approach or a line with unresolved
        intervals is returned for inspection. Such a line cannot yield legs.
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
        starts = self._access(a, departure_radius, yaw, True)
        stops = self._access(b, arrival_radius, finish, False)
        # Try reachable on-road entries before considering a separate manual transfer.
        # Avoid routing four times from a bay for which no surface has been surveyed.
        reachable = [
            p
            for p in starts
            if p.gap <= 14.2 and any(abs(h - p.point[2]) < 0.85 for h in self.levels(*a[:2]))
        ]
        if not reachable and not review:
            raise NoRoute("unverified_entry")
        excluded = set()
        candidate = None
        error = None
        for _ in range(4):
            try:
                ids, start, end = self._search(reachable or starts, stops, b, excluded)
            except NoRoute as exc:
                if review and reachable and len(reachable) < len(starts):
                    reachable = []
                    continue
                error = error or exc
                break
            roads = tuple(self.edges[i].road for i in ids)
            points = [self.vertices[roads[0].source], *(self.vertices[r.target] for r in roads)]
            offsets = np.array([r.offset for r in roads])
            try:
                base = lane(points, offsets, start.point, end.point)
                line = adjust(self.levels, base, points)
                joined = merge(self.levels, line, a, yaw, offsets[0])
                if finish is not None:
                    dx, dy = line[-1, :2] - line[-2, :2]
                    if math.cos(math.atan2(dy, dx) - finish) < math.cos(math.radians(35)):
                        excluded.add(ids[-1])
                        error = NoRoute("arrival_heading")
                        continue
                path = profile(self.levels, line if joined is None else joined, cruise)
            except NoRoute as exc:
                error = error or exc
                excluded.add(ids[0])
                continue
            route = Route(
                roads,
                path,
                math.dist(a[:2], path.xyz[0, :2]),
                math.dist(b[:2], path.xyz[-1, :2]),
                joined is not None,
            )
            if route.ready:
                candidate = route
                original = base
                break
            if candidate is None or (len(path.problems), route.entry_gap_m) < (
                len(candidate.path.problems),
                candidate.entry_gap_m,
            ):
                candidate = route
                original = base
            if not path.problems:
                if not reachable:
                    break
                excluded.add(ids[0])
                continue
            issue = path.problems[0]
            bad = path.xyz[int(np.searchsorted(path.along, (issue.start_m + issue.end_m) / 2))]

            def distance(i):
                edge = self.edges[i]
                t = sum((x - y) * d for x, y, d in zip(bad[:2], edge.point, edge.unit))
                return math.dist(edge.at(min(edge.length, max(0, t))), bad)

            excluded.add(min(ids, key=distance))
        if candidate is None:
            raise error or NoRoute("disconnected")
        if not candidate.path.problems:
            # Thin gaps can fall between metre-spaced control points and their
            # midpoints. Refine the chosen candidate independently before release.
            xyz = candidate.path.xyz
            checked = profile(self.levels, xyz, cruise, step=0.1)
            if checked.problems:
                refs = [
                    self.vertices[candidate.roads[0].source],
                    *(self.vertices[r.target] for r in candidate.roads),
                ]
                # Start from the original lane, so an earlier deviation cannot
                # shift a second correction over the edge of the carriageway.
                revised = adjust(self.levels, original, refs, dense=True)
                if candidate.joined:
                    revised = merge(self.levels, revised, a, yaw, candidate.roads[0].offset)
                if revised is not None:
                    refined = profile(self.levels, revised, cruise, step=0.1)
                    if len(refined.problems) < len(checked.problems):
                        checked = refined
            candidate = replace(candidate, path=checked)
        if candidate.ready or review:
            return candidate
        if candidate.path.problems:
            raise NoRoute(candidate.path.problems[0].reason)
        raise NoRoute("unverified_entry")
