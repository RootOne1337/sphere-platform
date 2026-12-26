"""Bind a standing hospital observation to a floor, bed and conditional walks.

Input player coordinates and graph contacts use different Z conventions.
No command is issued, no bed number assigned, and no door or floor crossing
is ever inserted into the walking graph.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .black_russia_interior import WalkMap
from .black_russia_interior_atlas import load_bundle
from .black_russia_ward import Evidence, Phase, WardState, advance

XYZ = tuple[float, float, float]
_FLOORS = {"hospital": 2500.0, "hospital_upper": 2505.0}
_STANDING_HEIGHT = 1.04


def _xyz(point) -> XYZ:
    a = np.asarray(point, dtype=float)
    if a.shape != (3,) or not np.isfinite(a).all():
        raise ValueError("Expected finite XYZ")
    return tuple(map(float, a))


@dataclass(frozen=True)
class Position:
    site: str
    avatar: XYZ
    node: int
    foot: XYZ
    component: int
    error: float


@dataclass(frozen=True)
class Bed:
    position: Position
    center: XYZ
    approach: XYZ
    distance_xy: float
    runner_up_xy: float


@dataclass(frozen=True)
class Obstacle:
    """Observed circular obstruction at floor XYZ. Radius excludes the walker."""

    foot: XYZ
    radius: float


@dataclass(frozen=True)
class Door:
    site: str
    threshold: XYZ
    before: XYZ
    reacquire: XYZ


@dataclass(frozen=True)
class Leg:
    walk: tuple[XYZ, ...]
    door: Door | None = None

    @property
    def metres(self) -> float:
        return sum(math.dist(a, b) for a, b in zip(self.walk, self.walk[1:]))


@dataclass(frozen=True)
class Plan:
    start: Position
    goal: Position
    legs: tuple[Leg, ...]

    @property
    def walk_metres(self) -> float:
        return sum(leg.metres for leg in self.legs)

    @property
    def gap_metres(self) -> float:
        return sum(math.dist(leg.door.before, leg.door.reacquire) for leg in self.legs if leg.door)


def _node(graph: WalkMap, index: int) -> XYZ:
    if type(index) is not int or not 0 <= index < len(graph.xyz):
        raise ValueError("Invalid hospital node")
    return _xyz(graph.xyz[index])


class Hospital:
    """Two independent atlas layers. Use one instance across observations."""

    def __init__(self, layers: dict[str, tuple[WalkMap, dict]]):
        if set(layers) != set(_FLOORS):
            raise ValueError("Both hospital layers are required")
        low, high = (layers[site][1] for site in _FLOORS)
        if (
            low.get("scene_fingerprint") != high.get("scene_fingerprint")
            or low["walker"] != high["walker"]
        ):
            raise ValueError("Floor layers use different geometry or body models")
        self._layers = {}
        self._components = {}
        for site, (graph, meta) in layers.items():
            if meta.get("site") != site or not np.all(abs(graph.xyz[:, 2] - _FLOORS[site]) < 0.30):
                raise ValueError("Mismatched hospital floor")
            for bed in meta["beds"]:
                point = _node(graph, bed["stop"])
                if math.dist(point, _xyz(bed["center"])) > 1.8:
                    raise ValueError("Bed stop and geometry disagree")
            for door in meta["doors"]:
                a, b = (_node(graph, k) for k in door["stops"])
                threshold = _xyz(door["threshold"])
                if (
                    not 1.0 <= math.dist(a, b) <= 2.8
                    or max(math.dist(s, threshold) for s in (a, b)) > 1.5
                    or math.dist(np.mean([a, b], axis=0), threshold) > 0.40
                ):
                    raise ValueError("Invalid door geometry")
            self._layers[site] = graph, meta
            self._components[site] = graph.components()

    @classmethod
    def load(cls, folder: str | Path) -> Hospital:
        return cls({name: load_bundle(Path(folder) / name) for name in _FLOORS})

    def locate(self, avatar_xyz: XYZ, *, expected: str | None = None) -> Position:
        """Only for a measured standing player. Never use lying, seated or ground XYZ."""
        avatar = _xyz(avatar_xyz)
        x, y, z = avatar
        contact = (x, y, z - _STANDING_HEIGHT)
        candidates = [site for site, level in _FLOORS.items() if abs(contact[2] - level) <= 0.16]
        if len(candidates) != 1 or (expected is not None and candidates[0] != expected):
            raise ValueError("Unsupported or unexpected hospital floor")
        site = candidates[0]
        graph, _ = self._layers[site]
        node = graph.nearest(contact, tolerance=0.25)
        foot = _node(graph, node)
        return Position(
            site, avatar, node, foot, int(self._components[site][node]), math.dist(contact, foot)
        )

    def bedside(self, avatar_xyz: XYZ, seen: Evidence, *, expected: str | None = None) -> Bed:
        """Return a unique same-room geometry candidate for an observed bedside prompt."""
        free = seen.ready and seen.free is not None and seen.occupied is None
        busy = seen.occupied is not None and seen.free is None and seen.start_y is not None
        if not (
            seen.hand
            and (free or busy)
            and seen.arc is not None
            and 0 < seen.arc < 0.96
            and seen.discharge_y is None
            and not seen.injury
            and not seen.choice
        ):
            raise ValueError("Missing active bedside evidence")
        pos = self.locate(avatar_xyz, expected=expected)
        graph, meta = self._layers[pos.site]
        options = []
        for obj in meta["beds"]:
            if self._components[pos.site][obj["stop"]] != pos.component:
                continue
            center = _xyz(obj["center"])
            options.append((math.dist(pos.avatar[:2], center[:2]), center, obj["stop"]))
        options.sort()
        if len(options) < 2 or options[0][0] > 1.85 or options[1][0] - options[0][0] < 0.4:
            raise ValueError("No unique bedside position")
        distance, center, node = options[0]
        return Bed(pos, center, _node(graph, node), distance, options[1][0])

    def recover(
        self, history: Sequence[Evidence], avatar_xyz: XYZ, *, expected: str | None = None
    ) -> tuple[Bed, WardState]:
        """Retrospectively verify direct ward entry when the choice panel was absent.

        The measured standing position must belong to the last frame, during
        treatment. The first frame must show the initial ward view. This cannot
        reconstruct a missed discharge or approve a respawn.
        """
        if not history:
            raise ValueError("Missing ward history")
        first = history[0]
        if (
            not first.ward
            or first.arc is None
            or not 0 < first.arc < 0.35
            or first.start_y is not None
            or first.discharge_y is not None
            or first.occupied is not None
            or any(item.injury or item.choice for item in history)
        ):
            raise ValueError("No clean direct ward entry")
        state = WardState(Phase.WARD)
        for item in history[1:]:
            state = advance(state, item)
        if state.phase not in (Phase.TREATING, Phase.HEALING):
            raise ValueError("Incomplete free-to-occupied sequence")
        return self.bedside(avatar_xyz, history[-1], expected=expected), state

    def plan(
        self,
        avatar_xyz: XYZ,
        destinations: Sequence[XYZ],
        *,
        expected: str | None = None,
        obstacles: Iterable[Obstacle] = (),
        closed: Iterable[XYZ] = (),
    ) -> Plan:
        """Choose among measured same-floor stops by door count then length.

        A closed leaf is specified by its atlas threshold XYZ. Every subsequent
        leg is conditional on checking the preceding door and reacquiring pose.
        """
        start = self.locate(avatar_xyz, expected=expected)
        goals = [self.locate(point, expected=start.site) for point in destinations]
        if not goals:
            raise ValueError("No measured destination")
        graph, meta = self._layers[start.site]
        obstacles = tuple(obstacles)
        radius = meta["walker"]["radius"]
        graph, blocked = _avoid(graph, _FLOORS[start.site], radius, obstacles)
        if blocked[start.node]:
            raise ValueError("Obstacle at current pose")
        labels = graph.components() if blocked.any() else self._components[start.site]
        doors = _available_doors(graph, meta["doors"], blocked, closed, obstacles, radius)
        targets = [goal for goal in goals if not blocked[goal.node]]
        candidates = []
        # Search component paths in order of increasing door count. Explore
        # parallel leaves independently even when they link the same rooms.
        frontier = [(start.node, (), frozenset([labels[start.node]]))]
        while frontier and not candidates:
            following = []
            for node, path, visited in frontier:
                for goal in targets:
                    if labels[goal.node] == labels[node]:
                        candidates.append((path, goal))
                for a, b, point in doors:
                    if labels[b] == labels[node]:
                        a, b = b, a
                    if labels[a] == labels[node] and labels[b] not in visited:
                        following.append((b, (*path, (a, b, point)), visited | {labels[b]}))
            frontier = following
        if not candidates:
            raise ValueError("No same-floor route past the reported obstacles")

        def assemble(path, goal):
            legs = []
            here = start.foot
            for src, dst, threshold in path:
                before, after = _node(graph, src), _node(graph, dst)
                door = Door(start.site, threshold, before, after)
                legs.append(Leg(tuple(map(_xyz, graph.route(here, before))), door))
                here = after
            legs.append(Leg(tuple(map(_xyz, graph.route(here, goal.foot)))))
            return Plan(start, goal, tuple(legs))

        return min(
            (assemble(path, goal) for path, goal in candidates),
            # Keep atlas order when parallel routes differ only by roundoff.
            key=lambda plan: round(plan.walk_metres + plan.gap_metres, 8),
        )

    def reacquire(self, door: Door, avatar_xyz: XYZ, *, observed: bool) -> Position:
        """Require observed passage plus a fresh fix close to the intended far side."""
        if observed is not True:
            raise ValueError("Passage not confirmed")
        pos = self.locate(avatar_xyz, expected=door.site)
        graph, meta = self._layers[pos.site]
        for leaf in meta["doors"]:
            if door.threshold != _xyz(leaf["threshold"]):
                continue
            ends = {_node(graph, k) for k in leaf["stops"]}
            if ends != {door.before, door.reacquire}:
                continue
            # A measurement may land one step beyond the far stop. Restrict
            # sideways error to less than half the spacing of the double leaves.
            direction = np.subtract(door.reacquire[:2], door.before[:2])
            direction /= np.linalg.norm(direction)
            delta = np.subtract(pos.foot[:2], door.reacquire[:2])
            ahead = np.dot(delta, direction)
            lateral = np.linalg.norm(delta - ahead * direction)
            target = graph.nearest(door.reacquire)
            if (
                -0.25 <= ahead <= 1.2
                and lateral <= 0.36
                and self._components[pos.site][target] == pos.component
            ):
                return pos
        raise ValueError("Fresh position does not confirm the intended door side")


def _avoid(graph: WalkMap, floor: float, radius: float, obstacles: Iterable[Obstacle]):
    """Inflate each occupied disc by body radius and half the longest cell edge."""
    denied = np.zeros(len(graph.xyz), dtype=bool)
    gap = graph.clearance.copy()
    for obstacle in obstacles:
        x, y, z = _xyz(obstacle.foot)
        if abs(z - floor) > 0.25 or not math.isfinite(obstacle.radius) or obstacle.radius <= 0:
            raise ValueError("Expected a positive obstruction on the active floor")
        distance = np.hypot(graph.xyz[:, 0] - x, graph.xyz[:, 1] - y) - obstacle.radius
        denied |= distance <= radius + graph.cell / math.sqrt(2)
        gap = np.minimum(gap, np.maximum(0, distance))
    if not denied.any():
        return graph, denied
    links = graph.links.copy()
    links[denied] = -1
    links[(links >= 0) & denied[links]] = -1
    return WalkMap(graph.xyz, links, gap, graph.cell), denied


def _intersects(a, b, obstacle, radius):
    # There is no walking edge across a door. Explicitly test the gap so that
    # a person standing on the threshold blocks it even with both stops clear.
    direction = b[:2] - a[:2]
    delta = np.asarray(obstacle.foot[:2]) - a[:2]
    t = np.clip(np.dot(delta, direction) / np.dot(direction, direction), 0, 1)
    return np.linalg.norm(delta - t * direction) <= obstacle.radius + radius


def _available_doors(
    graph: WalkMap,
    doors: list[dict],
    blocked: np.ndarray,
    closed: Iterable[XYZ],
    obstacles: tuple[Obstacle, ...],
    radius: float,
):
    excluded = {_xyz(pt) for pt in closed}
    out = []
    for door in doors:
        a, b = door["stops"]
        threshold = _xyz(door["threshold"])
        if threshold in excluded:
            excluded.remove(threshold)
            continue
        if blocked[a] or blocked[b]:
            continue
        if not any(_intersects(graph.xyz[a], graph.xyz[b], disc, radius) for disc in obstacles):
            out.append((a, b, threshold))
    if excluded:
        raise ValueError("Closed threshold not found on active floor")
    return out
