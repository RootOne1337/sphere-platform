"""Short inspectable steps on a measured, single-level mining walk surface.

The floor graph supplies topology. A curved graph path is never executed as a
straight gesture without testing its chord, the swept cells and all links.
No input, game data, device handles or external I/O.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from .black_russia_interior import WalkMap
from .black_russia_radar import Uncertain


def _xy(value):
    p = np.asarray(value, dtype=float)
    if p.shape != (2,) or not np.isfinite(p).all() or np.max(np.abs(p)) > 10_000:
        raise ValueError("finite local XY required")
    return p


def _angle(delta):
    return float(math.degrees(math.atan2(delta[1], delta[0])))


@dataclass(frozen=True)
class Step:
    """A suggested straight leg only. 'stop' is short of the target trigger."""

    point: tuple[float, float]
    bearing: float
    length: float
    minimum: float
    retreat: bool
    route_length: float


class MineFloor:
    """Index by XY only after validating that every column has one floor.

    Closures are local hypotheses from checked observations. Replacing the list
    builds fresh weights and does not mutate the source atlas.
    """

    def __init__(self, floor: WalkMap, *, closed=()):
        pos = np.asarray(floor.xyz, float)
        links = np.asarray(floor.links)
        gaps = np.asarray(floor.clearance, float)
        if (
            pos.ndim != 2
            or pos.shape[1] != 3
            or len(pos) < 2
            or links.ndim != 2
            or links.shape[0] != len(pos)
            or gaps.shape != (len(pos),)
            or not np.issubdtype(links.dtype, np.signedinteger)
            or np.any(links < -1)
            or np.any(links >= len(pos))
            or not np.isfinite(pos).all()
            or not np.isfinite(gaps).all()
            or np.min(gaps) < 0
            or not 0.1 <= floor.cell <= 0.30
            or np.ptp(pos[:, 2]) > 4.5
        ):
            raise ValueError("single walk surface required")
        self.tree = cKDTree(pos[:, :2], copy_data=True)
        self.cell = float(floor.cell)
        if self.tree.query_pairs(0.9 * self.cell):
            raise ValueError("overlapping floors")
        self.points = pos.copy()
        self.gap = gaps.copy()
        for center, radius in closed:
            if not 0.25 <= radius <= 2.5:
                raise ValueError("bounded obstacle required")
            nearby = self.tree.query_ball_point(_xy(center), r=radius + 1.5)
            if nearby:
                d = np.linalg.norm(self.points[nearby, :2] - center, axis=1) - radius
                self.gap[nearby] = np.minimum(self.gap[nearby], np.maximum(0, d))
        self.links = links.copy()
        a, k = np.where(links >= 0)
        b = links[a, k]
        delta = pos[a] - pos[b]
        if (
            np.max(np.abs(delta[:, :2]), initial=0) > self.cell * 1.01
            or np.max(np.abs(delta[:, 2]), initial=0) > 0.26
            or np.any(a == b)
        ):
            raise ValueError("invalid floor edge")
        space = np.minimum(self.gap[a], self.gap[b])
        weight = np.linalg.norm(delta, axis=1) * (1 + 16 * np.maximum(0, 1.28 - space) ** 2)
        valid = space >= 0.359
        self.graph = csr_matrix((weight[valid], (a[valid], b[valid])), shape=(len(pos), len(pos)))

    def locate(self, avatar_xyz, *, height=1.04):
        """Accept only a measured standing point on this support layer."""
        position = np.asarray(avatar_xyz, dtype=float)
        if position.shape != (3,) or not np.isfinite(position).all() or not 0.7 <= height <= 1.4:
            raise ValueError("invalid avatar")
        distance, node = self.tree.query(position[:2])
        if (
            distance > self.cell * 0.81
            or abs(position[2] - height - self.points[node, 2]) > 0.25
            or self.gap[node] < 0.359
        ):
            raise Uncertain("unverified_mine_floor")
        return int(node)

    def path(self, origin, target):
        """Choose an accessible support at or near the marker, never through a wall."""
        start = _xy(origin)
        goal = _xy(target)
        offset, first = self.tree.query(start)
        if offset > self.cell * 0.81 or self.gap[first] < 0.359:
            raise Uncertain("off_mesh")
        region = self.tree.query_ball_point(goal, 1.4)
        if not region:
            raise Uncertain("unknown_target")
        cost, back = dijkstra(self.graph, directed=True, indices=first, return_predecessors=True)
        candidates = np.asarray(sorted(region))
        dist = np.linalg.norm(self.points[candidates, :2] - goal, axis=1)
        # Follow the shortest walkable path all the way to the closest node.
        # A nearby, cheaper alternative might be on the wrong side of a railing.
        closest = int(candidates[np.argmin(dist)])
        if not math.isfinite(cost[closest]):
            raise Uncertain("disconnected_marker")
        route = [closest]
        while route[-1] != first:
            prev = int(back[route[-1]])
            if prev < 0 or len(route) > len(self.points):
                raise Uncertain("broken_path")
            route.append(prev)
        chain = self.points[route[::-1], :2].copy()
        chain[0] = start
        return chain

    def chord(self, origin, endpoint):
        """Test cell continuity and clearance at no more than 5 cm intervals."""
        a, b = _xy(origin), _xy(endpoint)
        length = float(np.linalg.norm(b - a))
        if not 0.1 <= length <= 7:
            raise Uncertain("chord_length")
        count = math.ceil(length / min(0.05, self.cell / 3))
        line = np.linspace(a, b, count + 1)
        dist, index = self.tree.query(line)
        if dist.max() > self.cell * 0.81:
            raise Uncertain("unsupported_chord")
        order = index[np.r_[True, np.diff(index) != 0]]
        if not np.all((self.links[order[:-1]] == order[1:, None]).any(axis=1)):
            raise Uncertain("closed_link")
        space = self.gap[index]
        z = np.flatnonzero(space >= 0.50)
        if (
            not len(z)
            or length * z[0] / count > 0.78
            or np.any(space[z[0] :] < 0.50)
            or space.min() < 0.359
            or np.any(np.diff(space[: z[0] + 1]) < -1e-6)
        ):
            raise Uncertain("narrow_chord")
        return float(space.min()), bool(z[0])

    def step(self, origin, target, *, limit=5.8):
        if not 0.8 <= limit <= 6.2:
            raise ValueError("bounded step required")
        start = _xy(origin)
        path = self.path(start, target)
        lengths = np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))
        if not len(lengths) or lengths[-1] < 0.8:
            raise Uncertain("near_target")
        options = []
        # Keep a shorter, better-centred leg when a long chord clips a corner.
        for j in np.flatnonzero(lengths <= limit + 0.5)[::-1] + 1:
            stop = path[j]
            length = float(np.linalg.norm(stop - start))
            if length < 0.80:
                continue
            if length > limit:
                continue
            u = (stop - start) / length
            relative = path[: j + 1] - start
            err = np.linalg.norm(relative - np.outer(np.clip(relative @ u, 0, length), u), axis=1)
            if np.max(err) > 0.80:
                continue
            try:
                minimum, escape = self.chord(start, stop)
            except Uncertain:
                continue
            if escape and length > 2.65:
                continue
            # Keep reserve throughout the stride. At the end even a small
            # displacement can put the next origin on the other side of a prop.
            # Ranking never relaxes the hard sweep check above.
            samples = start + np.linspace(0.1, 1.0, 19)[:, None] * (stop - start)
            safety = self.gap[self.tree.query(samples)[1]]
            risk = np.maximum(0, 1.0 - safety) / np.linspace(0.37, 1.0, 19)
            scores = (
                length
                - 7.5 * float(np.mean(risk))
                - 8.2 * float(max(0, 0.96 - min(safety[-13:])))
                - 1.55 * float(np.max(err))
            )
            options.append(
                (
                    scores,
                    Step(
                        tuple(map(float, stop)),
                        _angle(u),
                        length,
                        minimum,
                        escape,
                        float(lengths[-1]),
                    ),
                )
            )
        if not options:
            raise Uncertain("no_clear_step")
        return max(options, key=lambda pair: pair[0])[1]
