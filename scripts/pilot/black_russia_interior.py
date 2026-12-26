"""Layered walking graph from static collision solids, walls and floor samples.

No device I/O. XYZ is in the placement frame, Z is the foot contact level.
A route is a geometric hypothesis and never confirms player pose or a portal.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

import numpy as np

from .black_russia_interior_geometry import Collision, Placement


@dataclass(frozen=True)
class Walker:
    cell: float = 0.16
    radius: float = 0.36
    height: float = 1.85
    step: float = 0.25
    slope: float = 39.0

    def __post_init__(self):
        if not (
            0.10 <= self.cell <= 0.30
            and self.cell <= self.radius <= 1.0
            and 1.0 <= self.height <= 3.0
            and 0 < self.step < 0.50
            and 0 <= self.slope <= 50
        ):
            raise ValueError("Invalid walker dimensions or resolution")


def support_heights(scene, xy, walker: Walker = Walker()) -> list[tuple[float, str]]:
    """Exact point samples for comparing an observed pose with each possible floor.

    This independent point check uses original surfaces, before any grid
    rounding. It does not check body clearance or choose between decks.
    """
    xy = np.asarray(xy, float)
    if xy.shape != (2,) or not np.isfinite(xy).all() or len({p.area for p, _ in scene}) != 1:
        raise ValueError("Expected finite XY and a single area")
    found = set()
    for place, model in scene:
        local = (xy - place.xyz[:2]) @ place.axes()[:2, :2].T
        for a, b in model.boxes:
            if (a[:2] <= local).all() and (local <= b[:2]).all():
                found.add((float(b[2] + place.xyz[2]), model.name))
        tri = model.triangles
        near = (tri[:, :, :2].min(1) <= local).all(1) & (tri[:, :, :2].max(1) >= local).all(1)
        for a, b, c in tri[near]:
            normal = np.cross(b - a, c - a)
            if normal[2] >= -1e-10 or -normal[2] < np.linalg.norm(normal) * math.cos(
                math.radians(walker.slope)
            ):
                continue
            u, v = np.linalg.solve(np.column_stack([b - a, c - a])[:2], local - a[:2])
            if min(u, v, 1 - u - v) >= -1e-8:
                z = place.xyz[2] + a[2] * (1 - u - v) + b[2] * u + c[2] * v
                found.add((float(z), model.name))
    return sorted(found, reverse=True)


class _Surface:
    """Collect support points separately from occupied vertical intervals."""

    def __init__(self, bounds, walker: Walker):
        low, high = np.asarray(bounds, float)
        if low.shape != (3,) or not np.isfinite(bounds).all() or np.any(low >= high):
            raise ValueError("Expected finite, ordered XYZ limits")
        size = np.ceil((high[:2] - low[:2]) / walker.cell)
        if size.prod() > 400_000 or high[2] - low[2] > 50:
            raise ValueError("Select a smaller window")
        self.w, self.h = map(int, size)
        self.origin = low[:2] + walker.cell / 2
        self.zmin, self.zmax = low[2], high[2]
        self.walker = walker
        self.floors = []
        self.spans = []
        self.samples = 0

    def cells(self, low, high):
        x0, y0 = np.maximum(0, np.ceil(low)).astype(int)
        x1, y1 = np.minimum([self.w - 1, self.h - 1], np.floor(high)).astype(int)
        if x1 < x0 or y1 < y0:
            return (np.empty(0, dtype=int),) * 3
        y, x = np.mgrid[y0 : y1 + 1, x0 : x1 + 1].reshape(2, -1)
        return x, y, y * self.w + x

    def block(self, cells, low, high):
        if not cells.size:
            return
        self.samples += cells.size
        if self.samples > 3_000_000:
            raise ValueError("Too many collision samples in window")
        self.spans.append(np.column_stack(np.broadcast_arrays(cells, low, high)))

    def solid(self, model: Collision, place: Placement):
        axes = place.axes()
        cell = self.walker.cell
        pad = math.sqrt(0.5)
        for low, high in model.boxes:
            a, b, z = (low + high) / 2 @ axes + place.xyz
            dx, dy, dz = (high - low) / 2
            mid = ([a, b] - self.origin) / cell
            extent = (np.array([dx, dy]) @ np.abs(axes[:2, :2])) / cell + pad
            x, y, idx = self.cells(mid - extent, mid + extent)
            if not idx.size:
                continue
            u, v = np.abs(axes[:2, :2] @ np.stack([x - mid[0], y - mid[1]]))
            body = (u <= dx / cell + pad) & (v <= dy / cell + pad)
            self.block(idx[body], z - dz, z + dz)
            interior = idx[(u <= dx / cell) & (v <= dy / cell)]
            if interior.size:
                self.floors.append(np.column_stack([interior, np.full(interior.size, z + dz)]))
        for sphere in model.spheres:
            a, b, z = sphere[:3] @ axes + place.xyz
            mid = ([a, b] - self.origin) / cell
            extent = sphere[3] / cell + pad
            x, y, idx = self.cells(mid - extent, mid + extent)
            dist = np.maximum(np.hypot(x - mid[0], y - mid[1]) - pad, 0) * cell
            inside = dist <= sphere[3]
            dz = np.sqrt(np.maximum(0, sphere[3] ** 2 - dist[inside] ** 2))
            self.block(idx[inside], z - dz, z + dz)

    def mesh(self, model: Collision, place: Placement):
        tri = model.triangles @ place.axes() + place.xyz
        low, high = tri.min(axis=1), tri.max(axis=1)
        upper = self.origin + self.walker.cell * np.array([self.w, self.h])
        tri = tri[
            (high[:, 2] >= self.zmin)
            & (low[:, 2] <= self.zmax + self.walker.height)
            & (high[:, :2] >= self.origin - self.walker.cell).all(1)
            & (low[:, :2] <= upper).all(1)
        ]
        if not len(tri):
            return
        normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        # The CED2 face winding seen from the supported side is clockwise.
        top = -normals[:, 2] >= np.linalg.norm(normals, axis=1) * math.cos(
            math.radians(self.walker.slope)
        )
        tri[:, :, :2] = (tri[:, :, :2] - self.origin) / self.walker.cell
        self.edges(tri)
        for t, n, floor in zip(tri, normals, top):
            if abs(n[2]) < 1e-10:
                continue
            x, y, idx = self.cells(t[:, :2].min(0), t[:, :2].max(0))
            if not idx.size:
                continue
            ox, oy, oz = t[0]
            a, b, c = t[1] - t[0]
            d, e, f = t[2] - t[0]
            det = a * e - b * d
            u = ((x - ox) * e - (y - oy) * d) / det
            v = ((y - oy) * a - (x - ox) * b) / det
            hit = (u >= -1e-8) & (v >= -1e-8) & (u + v <= 1.00000001)
            if hit.any():
                z = oz + u[hit] * c + v[hit] * f
                idx = idx[hit]
                self.block(idx, z, z)
                if floor:
                    self.floors.append(np.column_stack([idx, z]))

    def edges(self, tri):
        # A vertical wall may have zero area in plan view. Rasterize the three
        # edges together and keep the full height span per face and cell.
        src = tri.reshape(-1, 3)
        vec = np.roll(tri, -1, axis=1).reshape(-1, 3) - src
        count = np.ceil(np.max(np.abs(vec[:, :2]), axis=1) * 3).astype(int) + 1
        if count.sum() > 2_000_000:
            raise ValueError("Too many triangle edges")
        rows = np.repeat(np.arange(len(count)), count)
        offset = np.arange(len(rows)) - (np.cumsum(count) - count)[rows]
        frac = offset / np.maximum(1, count[rows] - 1)
        x, y, z = (src[rows] + vec[rows] * frac[:, None]).T
        x, y = np.floor([x + 0.5, y + 0.5]).astype(int)
        ok = (x >= 0) & (y >= 0) & (x < self.w) & (y < self.h)
        if not ok.any():
            return
        area = self.w * self.h
        ids = rows[ok] // 3 * area + y[ok] * self.w + x[ok]
        order = np.argsort(ids)
        ids, z = ids[order], z[ok][order]
        cuts = np.r_[0, np.flatnonzero(np.diff(ids)) + 1]
        self.block(ids[cuts] % area, np.minimum.reduceat(z, cuts), np.maximum.reduceat(z, cuts))

    def levels(self):
        if not self.floors:
            raise ValueError("No supported floor in this window")
        hits = np.concatenate(self.floors)
        hits = hits[(hits[:, 1] >= self.zmin) & (hits[:, 1] <= self.zmax)]
        if not len(hits):
            raise ValueError("No floor at the selected height")
        ids, z = hits[np.lexsort((-hits[:, 1], hits[:, 0]))].T
        # Rails and other small offsets count as one floor, using the upper surface.
        keep = np.r_[True, (np.diff(ids) != 0) | (np.diff(z) < -self.walker.step)]
        ids, z = ids[keep].astype(int), z[keep]
        first = np.unique(ids, return_counts=True)[1]
        rank = np.arange(len(ids)) - np.repeat(np.cumsum(first) - first, first)
        if rank.max() >= 32:
            raise ValueError("Too many overlapping surfaces")
        layers = np.full((rank.max() + 1, self.h * self.w), np.nan)
        layers[rank, ids] = z
        where, low, high = np.concatenate(self.spans).T
        where = where.astype(int)
        for row in layers:
            support = row[where]
            overlap = (high > support + self.walker.step) & (low < support + self.walker.height)
            row[where[overlap]] = np.nan
        return layers[np.isfinite(layers).any(1)]


# Cardinal directions followed by the diagonals between successive pairs.
_OFFSETS = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (-1, -1), (1, -1))


@dataclass(frozen=True)
class WalkMap:
    xyz: np.ndarray
    links: np.ndarray
    clearance: np.ndarray
    cell: float

    def nearest(self, point, *, tolerance=0.25) -> int:
        """A contact XYZ is mandatory, including for overlapping decks."""
        point = np.asarray(point, float)
        if point.shape != (3,) or not np.isfinite(point).all() or not 0 < tolerance <= 1:
            raise ValueError("Expected floor XYZ and bounded tolerance")
        d = np.linalg.norm(self.xyz - point, axis=1)
        near = int(d.argmin())
        if d[near] > tolerance:
            raise ValueError("No accessible support close to the requested point")
        return near

    def components(self) -> np.ndarray:
        """Return component indices, ordered largest first for map inspection."""
        labels = np.full(len(self.xyz), -1, dtype=np.int32)
        sizes = []
        for i in range(len(labels)):
            if labels[i] >= 0:
                continue
            labels[i] = len(sizes)
            queue = [i]
            for node in queue:
                for other in self.links[node]:
                    if other >= 0 and labels[other] < 0:
                        labels[other] = labels[i]
                        queue.append(int(other))
            sizes.append(len(queue))
        order = np.argsort(-np.array(sizes), kind="stable")
        return np.argsort(order)[labels]

    def route(self, start, end, *, tolerance=0.25, min_clearance=0.0) -> np.ndarray:
        """A* path of consecutive 3D nodes. Favor clearance over wall hugging."""
        first, last = (
            self.nearest(start, tolerance=tolerance),
            self.nearest(end, tolerance=tolerance),
        )
        if not 0 <= min_clearance <= min(self.clearance[first], self.clearance[last]):
            raise ValueError("Insufficient clearance at route endpoint")
        score = np.full(len(self.xyz), np.inf)
        score[first] = 0.0
        parent = np.full(len(self.xyz), -1, dtype=np.int32)
        remaining = np.linalg.norm(self.xyz - self.xyz[last], axis=1)
        todo = [(remaining[first], 0.0, first)]
        while todo:
            _, cost, here = heapq.heappop(todo)
            if here == last:
                nodes = [last]
                while nodes[-1] != first:
                    nodes.append(int(parent[nodes[-1]]))
                return self.xyz[nodes[::-1]]
            if cost > score[here]:
                continue
            for other in self.links[here]:
                if other < 0 or self.clearance[other] < min_clearance:
                    continue
                gap = min(self.clearance[here], self.clearance[other])
                trial = cost + math.dist(self.xyz[here], self.xyz[other]) * (
                    1 + 4 * max(0, 0.88 - gap) ** 2
                )
                if trial < score[other]:
                    score[other] = trial
                    parent[other] = here
                    heapq.heappush(todo, (trial + remaining[other], trial, int(other)))
        raise ValueError("Disconnected walking surfaces")


def _topology(surface: _Surface) -> WalkMap:
    layers = surface.levels()
    person = surface.walker
    cell = person.cell
    gradient = math.tan(math.radians(person.slope))
    rank, ids = np.nonzero(np.isfinite(layers))
    x, y = ids % surface.w, ids // surface.w
    z = layers[rank, ids]
    valid = np.ones(len(z), bool)
    # Require support across a disk, including neighboring cells that just
    # touch the footprint. A different level can never bridge a hole.
    reach = math.ceil(person.radius / cell + 0.5)
    for dx in range(-reach, reach + 1):
        for dy in range(-reach, reach + 1):
            dist = math.hypot(dx, dy) * cell
            if not 0 < dist <= person.radius + 0.5 * cell:
                continue
            valid &= (x + dx >= 0) & (x + dx < surface.w) & (y + dy >= 0) & (y + dy < surface.h)
            shifted = np.clip(ids + dx + surface.w * dy, 0, layers.shape[1] - 1)
            valid &= (
                np.abs(layers[:, shifted] - z) <= max(person.step, gradient * dist + 0.03)
            ).any(0)
    if not valid.any():
        raise ValueError("No clearance for this walker")
    rank, ids, x, y, z = [v[valid] for v in (rank, ids, x, y, z)]
    xyz = np.column_stack([np.column_stack([x, y]) * cell + surface.origin, z])
    node = np.full(layers.shape, -1, dtype=np.int32)
    node[rank, ids] = np.arange(len(ids))
    links = np.full((len(ids), 8), -1, dtype=np.int32)
    for j, (dx, dy) in enumerate(_OFFSETS):
        shifted = ids + dx + surface.w * dy
        step = max(person.step, gradient * cell * math.hypot(dx, dy))
        match = (np.abs(layers[:, shifted] - z) <= step) & (node[:, shifted] >= 0)
        links[:, j] = np.where(match, node[:, shifted], -1).max(0)
        links[match.sum(0) != 1, j] = -1
    # A diagonal requires the same endpoint via *both* orthogonal moves.
    for j in range(4):
        k = (j + 1) % 4
        a, b = links[:, j], links[:, k]
        target = links[:, 4 + j]
        target[(a < 0) | (b < 0) | (links[a, k] != target) | (links[b, j] != target)] = -1

    # Clearance score = radius plus whole intact neighbor rings, capped at
    # one extra metre. A grid ranking, not a continuous distance certificate.
    cap = person.radius + 1
    gap = np.where((links < 0).any(1), person.radius, cap)
    for _ in range(math.ceil(1 / cell)):
        gap = np.minimum(gap, np.where(links >= 0, gap[links] + cell, cap).min(1))
    return WalkMap(xyz, links, gap, cell)


def digitize(
    scene: list[tuple[Placement, Collision]], bounds, walker: Walker = Walker()
) -> WalkMap:
    """Build a bounded graph without flattening bridges or joining area IDs."""
    if len({p.area for p, _ in scene}) != 1:
        raise ValueError("Expected one placement area")
    surface = _Surface(bounds, walker)
    for place, model in scene:
        surface.solid(model, place)
        surface.mesh(model, place)
    return _topology(surface)
