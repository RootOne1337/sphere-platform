"""Propose alternate pedestrian routes from the original pavement polygons."""

import argparse
import json
import math
import time
from collections import defaultdict, deque
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree

from scripts.pilot.world_map_lab.pedestrian_clearance import continuous_floor
from scripts.pilot.world_map_lab.pedestrian_crossing import surface_kind
from scripts.pilot.world_map_lab.pedestrian_surface import FootSurface
from scripts.pilot.world_map_lab.world_navmesh import Network, TILE, checksum


SPACING = 0.67
MAX_SIDE = 2048


def source_masks(surface, bounds, *, oversample=1, spacing=SPACING):
    lo, hi = np.asarray(bounds, dtype=float).reshape(2, 3)
    width, height = np.ceil((hi[:2] - lo[:2]) / spacing).astype(int)
    if not 1 <= width <= MAX_SIDE or not 1 <= height <= MAX_SIDE or not lo[2] < hi[2]:
        raise ValueError("invalid corridor bounds")
    if oversample not in (1, 4):
        raise ValueError("unsupported source mask scale")
    foot = np.zeros((height * oversample, width * oversample), np.uint8)
    road = np.zeros_like(foot)
    ox, oy = surface.origin
    tiles = [
        (tx, ty)
        for tx in range(math.floor((lo[0] - ox) / TILE), math.floor((hi[0] - ox) / TILE) + 1)
        for ty in range(math.floor((oy - hi[1]) / TILE), math.floor((oy - lo[1]) / TILE) + 1)
    ]
    chunks = {index for tile in tiles for index in surface.index.get(tile, ())}
    for index in sorted(chunks):
        offset, n, kind, bottom, top = surface.chunks[index]
        if kind not in (3, 4, 5) or bottom > hi[2] or top < lo[2]:
            continue
        tris = np.ndarray((n, 3, 3), "<f4", surface.data, offset)
        xy, z = tris[:, :, :2], tris[:, :, 2].mean(axis=1)
        keep = (
            (xy.max(axis=1) >= lo[:2]).all(axis=1)
            & (xy.min(axis=1) <= hi[:2]).all(axis=1)
            & (z >= lo[2]) & (z <= hi[2])
        )
        grid = np.rint((xy[keep] - lo[:2]) * (16 * oversample / spacing)).astype(np.int32)
        for triangle in grid:
            cv2.fillConvexPoly(road if kind == 3 else foot, triangle, 1, shift=4)
    # A graph diagonal needs both orthogonal cells. Point contacts alone do not connect islands.
    if oversample > 1:
        foot = foot[::oversample, ::oversample].copy()
        road = road[::oversample, ::oversample].copy()
    labels, _ = ndimage.label(foot)
    eligible = np.bincount(labels.ravel()) >= 7
    eligible[0] = False
    foot[~eligible[labels]] = 0
    labels[foot == 0] = 0
    return foot, road, labels


def crossing_choices(foot, road, labels):
    """Collect short transverse candidates between pavement islands."""
    edges = np.argwhere(foot.astype(bool) & ~ndimage.binary_erosion(foot))[::5]
    steps = np.arange(1, 34)
    choices = defaultdict(set)
    for angle in np.arange(16) * math.tau / 16:
        offset = np.rint(steps[:, None] * [math.sin(angle), math.cos(angle)]).astype(int)
        rays = edges[:, None, :] + offset
        inside = ((rays >= 0) & (rays < np.array(foot.shape))).all(axis=(1, 2))
        starts, rays = edges[inside], rays[inside]
        rows, cols = rays[:, :, 0], rays[:, :, 1]
        home = labels[starts[:, 0], starts[:, 1]]
        along = labels[rows, cols]
        exits = (along > 0) & (along != home[:, None])
        distance = exits.argmax(axis=1)
        for index in np.flatnonzero(exits.any(axis=1) & (distance >= 3)):
            stop = distance[index]
            if np.count_nonzero(along[index, :stop] == 0) < 3:
                continue
            if np.count_nonzero(road[rows[index, :stop], cols[index, :stop]]) < stop * .48:
                continue
            start, end = starts[index], rays[index, stop]
            first_label, second_label = home[index], along[index, stop]
            if first_label > second_label:
                first_label, second_label, start, end = second_label, first_label, end, start
            choices[first_label, second_label].add((*start.tolist(), *end.tolist()))
    return choices


def spread_chords(group):
    """Try distinct sections of the road before neighboring alternatives."""
    span = round(4 / SPACING)
    sections = defaultdict(deque)
    for r, c, rr, cc in sorted(group, key=lambda chord: (
        (chord[2] - chord[0]) ** 2 + (chord[3] - chord[1]) ** 2, chord,
    )):
        sections[(r + rr) // (2 * span), (c + cc) // (2 * span)].append((r, c, rr, cc))
    queue = deque(sections.values())
    while queue:
        section = queue.popleft()
        yield section.popleft()
        if section:
            queue.append(section)


def verified_chords(nav, surface, bounds, choices):
    x, y, low, _, _, high = bounds

    @lru_cache(maxsize=4096)
    def endpoint(r, c):
        px, py = x + c * SPACING, y + r * SPACING
        return [(px, py, z) for z in nav.levels(px, py) if low <= z <= high]

    result = []
    for group in choices.values():
        kept = []
        checked = 0
        for r, c, rr, cc in spread_chords(group):
            midpoint = ((r + rr) / 2, (c + cc) / 2)
            if any(math.dist(midpoint, other) < 8 / SPACING for other in kept):
                continue
            pairs = [(a, b) for a in endpoint(r, c) for b in endpoint(rr, cc)
                     if abs(a[2] - b[2]) <= .45]
            if not pairs:
                continue
            checked += 1
            if any(surface.crossings_on([a, b]) for a, b in sorted(
                pairs, key=lambda pair: abs(pair[0][2] - pair[1][2]),
            )):
                kept.append(midpoint)
                result.append([r, c, rr, cc])
            if len(kept) >= 12 or checked >= 48:
                break
    return np.asarray(result, dtype=np.int32).reshape(-1, 4)


def bake_zone(nav, surface, bounds, output):
    if checksum(surface.geometry_path) != nav.meta["geometrySha256"]:
        raise ValueError("corridor and walk mesh have different source geometry")
    foot, road, labels = source_masks(surface, bounds)
    chords = verified_chords(nav, surface, bounds, crossing_choices(foot, road, labels))
    metadata = {
        "revision": nav.meta["placementRevision"],
        "geometrySha256": nav.meta["geometrySha256"],
        "bounds": list(bounds),
        "shape": list(foot.shape),
        "spacing": SPACING,
    }
    with output.with_suffix(".pending").open("wb") as stream:
        np.savez_compressed(stream, meta=json.dumps(metadata), foot=foot, chords=chords)
    output.with_suffix(".pending").replace(output)
    return int(foot.sum()), len(chords)


class CorridorGrid:
    def __init__(self, nav, surface, bounds, foot, chords):
        self.nav = nav
        self.surface = surface
        cells = np.argwhere(foot)
        if not len(cells):
            raise ValueError("corridor has no source paving")
        self.xy = np.asarray(bounds[:2]) + cells[:, ::-1] * SPACING
        self.tree = cKDTree(self.xy)
        self.link = lru_cache(maxsize=12000)(self.link)
        index = np.full(foot.shape, -1, np.int32)
        index[cells[:, 0], cells[:, 1]] = np.arange(len(cells))
        width = ndimage.distance_transform_edt(foot)
        edges = []
        for dy, dx in ((1, 0), (0, 1), (1, 1), (1, -1)):
            r, c = cells.T
            inside = (r + dy < foot.shape[0]) & (c + dx >= 0) & (c + dx < foot.shape[1])
            r, c = r[inside], c[inside]
            rr, cc = r + dy, c + dx
            connected = (foot[rr, cc] > 0) & (foot[r, cc] > 0) & (foot[rr, c] > 0)
            r, c, rr, cc = (p[connected] for p in (r, c, rr, cc))
            cost = SPACING * math.hypot(dx, dy) * (1 + .15 / np.minimum(width[r, c], width[rr, cc]))
            edges.append((index[r, c], index[rr, cc], cost))
        r, c, rr, cc = chords.T
        starts, ends = index[r, c], index[rr, cc]
        if (starts < 0).any() or (ends < 0).any():
            raise ValueError("crossing ends outside the source pavement")
        edges.append((starts, ends, 1.16 * SPACING * np.hypot(rr - r, cc - c)))
        self.starts, self.ends, self.cost = (np.concatenate(values) for values in zip(*edges))
        self.edge_xy = self.xy[self.starts]
        self.edge_delta = self.xy[self.ends] - self.edge_xy
        self.edge_length2 = np.maximum((self.edge_delta**2).sum(axis=1), 1e-8)
        self.graph = self.graph_for(slice(None))
        _, self.components = connected_components(self.graph, directed=False)

    def graph_for(self, use):
        a, b, cost = self.starts[use], self.ends[use], self.cost[use]
        return sparse.coo_matrix(
            (np.r_[cost, cost], (np.r_[a, b], np.r_[b, a])), shape=(len(self.xy), len(self.xy))
        ).tocsr()

    def port(self, point):
        distances, indices = self.tree.query(point[:2], k=8, distance_upper_bound=2)
        for distance, index in zip(distances, indices):
            if not math.isfinite(distance):
                break
            xy = self.xy[index]
            for height in sorted(self.nav.levels(*xy), key=lambda z: abs(z - point[2])):
                if abs(height - point[2]) <= .4 and self.surface.paved_route([point, [*xy, height]]):
                    return int(index)
        return None

    def guide(self, path, start, end):
        nodes = self.xy[path]
        breaks = np.flatnonzero(np.linalg.norm(np.diff(nodes, axis=0), axis=1) > SPACING * 1.45) + 1
        points = [list(start)]
        for section in np.split(nodes, breaks):
            line = cv2.approxPolyDP(section.astype(np.float32), .10, False).reshape(-1, 2)
            positions = [line[0]]
            for a, b in zip(line, line[1:]):
                positions.extend(np.linspace(a, b, max(2, math.ceil(math.dist(a, b) / 5) + 1))[1:])
            for xy in positions:
                z = min(self.nav.levels(*xy), key=lambda z: abs(z - points[-1][2]), default=None)
                if z is not None and abs(z - points[-1][2]) <= 1.3:
                    point = [*map(float, xy), z]
                    if math.dist(points[-1], point) > .05:
                        points.append(point)
        points.append(list(end))
        return points

    def first_failure(self, start, end):
        length = math.dist(start, end)
        sample = self.surface._measure(start, end, samples=max(3, math.ceil(length / .25) + 1))
        a, b = np.asarray(start), np.asarray(end)
        if sample["bodyIntersections"]:
            ratio = np.clip(sample["blockedFrom"] / max(length, .001), 0, 1)
            return a + ratio * (b - a)
        points = np.linspace(a, b, len(sample["profile"]))
        for point, row in zip(points, sample["profile"]):
            if not continuous_floor({"profile": [row]}) or surface_kind(row) is None:
                return point
        return points[len(points) // 2]

    def link(self, start, end):
        if self.surface.crossings_on([start, end]) is not None:
            return [end], None
        dist = math.dist(start, end)
        for flags in ({"pavement": True}, {"pavement": True, "crossings": True}, {}):
            route = self.nav.route(start, end, **flags)
            if route["status"] != "complete" or route["length"] > 2 * dist + 3:
                continue
            points = [start, *route["path"], end]
            if self.surface.crossings_on(points) is not None:
                return points[1:], None
        failure = self.first_failure(start, end)
        if dist <= 16:
            dx, dy = np.subtract(end[:2], start[:2]) / max(math.dist(start[:2], end[:2]), .01)
            for distance in (.35, -.35, .65, -.65, 1., -1., 1.5, -1.5, 2.2, -2.2):
                xy = failure[:2] + distance * np.array([-dy, dx])
                z = min(self.nav.levels(*xy), key=lambda z: abs(z - failure[2]), default=None)
                if z is None or abs(z - failure[2]) >= .4:
                    continue
                anchor = [*xy.tolist(), z]
                if self.surface.crossings_on([start, anchor, end]) is not None:
                    return [anchor, end], None
        return None, failure

    def route(self, start, end, *, deadline, max_attempts=8, avoid_radius=.45, trace=None):
        first, last = self.port(start), self.port(end)
        if first is None or last is None or self.components[first] != self.components[last]:
            return None
        available = np.ones(len(self.starts), dtype=bool)
        graph = self.graph
        limit = 4 * math.dist(start, end) + 100
        for _ in range(max_attempts):
            if time.monotonic() >= deadline:
                return None
            dist, parent = dijkstra(graph, indices=first, return_predecessors=True, limit=limit)
            if not math.isfinite(dist[last]):
                return None
            indices = [last]
            while indices[-1] != first:
                indices.append(int(parent[indices[-1]]))
            guide = self.guide(indices[::-1], start, end)
            path, fault = [guide[0]], None
            for a, b in zip(guide, guide[1:]):
                if time.monotonic() >= deadline:
                    return None
                if math.dist(a, b) < .05:
                    continue
                points, fault = self.link(tuple(a), tuple(b))
                if points is None:
                    break
                path.extend(points)
            if fault is None:
                path.append(list(end))
                gaps = []
                crossing = self.surface.crossings_on(path, on_unclassified=gaps.append)
                if crossing is not None:
                    length = sum(math.dist(a, b) for a, b in zip(path, path[1:]))
                    return dict(status="complete", path=path, length=length, crossings=crossing)
                if not gaps:
                    if trace is None:
                        return None
                    pair=next(((a,b) for a,b in zip(path,path[1:]) if math.dist(a,b)>.05
                               and self.surface.crossings_on([a,b]) is None),None)
                    if pair is None:
                        trace.append({"reason":"combined_surface_check"})
                        return None
                    fault=self.first_failure(*map(np.asarray,pair))
                else:
                    fault = gaps[0]
            if trace is not None:
                trace.append({"reason":"geometry_rejected","point":np.asarray(fault).tolist()})
            offset = np.asarray(fault[:2]) - self.edge_xy
            phase = np.clip(np.einsum("ij,ij->i", offset, self.edge_delta) / self.edge_length2, 0, 1)
            nearby = np.linalg.norm(offset - phase[:, None] * self.edge_delta, axis=1) <= avoid_radius
            if not (nearby & available).any():
                if trace is None:
                    return None
                # A smoothed guide can miss the grid edge that generated it.
                # Prune that particular used edge before looking for an alternative.
                xy=self.xy[np.asarray(indices)]
                distances=np.linalg.norm((xy[1:]+xy[:-1])*.5-np.asarray(fault[:2]),axis=1)
                j=int(np.argmin(distances))
                a,b=indices[j:j+2]
                nearby=((self.starts==a)&(self.ends==b))|((self.starts==b)&(self.ends==a))
                if not (nearby & available).any():
                    return None
            available &= ~nearby
            graph = self.graph_for(available)
        return None


class PedestrianCorridors:
    def __init__(self, nav, surface, files):
        self.nav, self.surface = nav, surface
        self.zones = []
        if checksum(surface.geometry_path) != nav.meta["geometrySha256"]:
            raise ValueError("corridor and walk mesh have different source geometry")
        for file in files:
            with np.load(file, allow_pickle=False) as data:
                meta = json.loads(data["meta"].item())
            if (
                meta["revision"] != nav.meta["placementRevision"]
                or meta["geometrySha256"] != nav.meta["geometrySha256"]
                or meta["spacing"] != SPACING
                or len(meta["shape"]) != 2
                or not all(1 <= dim <= MAX_SIDE for dim in meta["shape"])
            ):
                raise ValueError("corridor and walk mesh have different source geometry")
            lo, hi = np.asarray(meta["bounds"], dtype=float).reshape(2, 3)
            if not np.isfinite([lo, hi]).all() or not (hi > lo).all():
                raise ValueError("invalid corridor bounds")
            if list(np.ceil((hi[:2] - lo[:2])[::-1] / SPACING).astype(int)) != meta["shape"]:
                raise ValueError("corridor bounds differ from the grid")
            self.zones.append((file, meta))
        self.load = lru_cache(maxsize=2)(self.load)

    def load(self, index):
        file, meta = self.zones[index]
        with np.load(file, allow_pickle=False) as data:
            if json.loads(data["meta"].item()) != meta:
                raise ValueError("baked corridor changed after loading")
            foot, chords = data["foot"], data["chords"]
        if (
            foot.shape != tuple(meta["shape"]) or foot.dtype != np.uint8
            or chords.ndim != 2 or chords.shape[1] != 4 or chords.dtype.kind not in "iu"
        ):
            raise ValueError("invalid baked pavement grid")
        if (chords < 0).any() or (chords >= np.tile(foot.shape, 2)).any():
            raise ValueError("invalid baked crossing chord")
        return CorridorGrid(self.nav, self.surface, meta["bounds"], foot, chords)

    def route(self, start, end):
        deadline = time.monotonic() + 8
        points = np.asarray([start, end], dtype=float)
        for index, (_, meta) in enumerate(self.zones):
            now = time.monotonic()
            if now >= deadline:
                break
            lo, hi = np.reshape(meta["bounds"], (2, 3))
            if (points >= lo).all() and (points <= hi).all():
                # An overlapping prior pack can still offer a fully verified
                # path if the first projected graph exhausts its alternatives.
                result = self.load(index).route(start, end, deadline=min(deadline, now + 4))
                if result is not None:
                    return result
        return None


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder", required=True, type=Path)
    cli.add_argument("--bounds", required=True, nargs=6, type=float)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    from scripts.pilot.world_map_lab.serve_world_navmesh import pedestrian_release

    with Network(pedestrian_release(args.folder), "walk") as nav:
        surface = FootSurface(args.folder, SimpleNamespace(meta=nav.meta), pavement=True, check_visibility=False)
        cells, links = bake_zone(nav, surface, args.bounds, args.output)
        print(f"{cells:,} pavement cells and {links} verified crossing chords", flush=True)
