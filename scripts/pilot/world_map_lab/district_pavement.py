"""Build a bounded source-geometry corridor around both pedestrian stops."""

import math
import time
from heapq import heappop, heappush

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from scripts.pilot.world_map_lab.pedestrian_corridor import (
    CorridorGrid,
    SPACING,
    crossing_choices,
    source_masks,
    verified_chords,
)
from scripts.pilot.world_map_lab.serve_world_navmesh import movement_step


def blocked_segment(nav, path):
    current = path[0]
    for i, (a, b) in enumerate(zip(path, path[1:])):
        count = math.ceil(math.dist(a[:2], b[:2]) / 0.45)
        for xy in np.linspace(a[:2], b[:2], count + 1)[1:]:
            if math.dist(current[:2], xy) > 1.1:
                return i
            step = movement_step(nav, current, xy, "walk")
            current = step["position"]
            if math.dist(current[:2], xy) > 0.22:
                return i
        if abs(current[2] - b[2]) > 0.45:
            return i
    return None


def pavement_detour(surface, nav, start, end):
    # A small native-mesh obstacle can be narrower than a polygon in the source
    # sidewalk layer. Search at walking-step scale and check both surfaces.
    direct = math.dist(start[:2], end[:2])
    if direct > 18:
        return None
    goal = end[:2]

    def valid(a, b):
        return blocked_segment(nav, [a, b]) is None and surface.crossings_on([a, b]) == []

    heap = [(direct, 0.0, (0, 0))]
    parents = {(0, 0): None}
    costs = {(0, 0): 0.0}
    points = {(0, 0): list(start)}
    visited = 0
    while heap and visited < 360:
        _, distance, cell = heappop(heap)
        if distance != costs[cell]:
            continue
        visited += 1
        p = points[cell]
        if math.dist(p[:2], goal) < 4 and valid(p, end):
            path = [list(end)]
            while cell is not None:
                path.append(points[cell])
                cell = parents[cell]
            return path[::-1]
        for dx, dy in ((0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            c = (cell[0] + dx, cell[1] + dy)
            xy = [start[0] + c[0] * 0.55, start[1] + c[1] * 0.55]
            g = distance + 0.55 * math.hypot(dx, dy)
            h = math.dist(xy, goal)
            if g >= costs.get(c, math.inf) or g + h > 1.55 * direct + 5:
                continue
            levels = nav.levels(*xy)
            z = min(levels, key=lambda z: abs(z - p[2]), default=None)
            if z is None or abs(z - p[2]) > 0.35:
                continue
            q = [*xy, z]
            if valid(p, q):
                costs[c] = g
                parents[c] = cell
                points[c] = q
                heappush(heap, (g + h, g, c))
    return None


def executable_route(surface, nav, path):
    # Source polygons can span a boundary of the eroded walk mesh. Validate
    # actual small steps; bridge a blocked leg only via a native mesh path.
    path = list(path)
    for _ in range(8):
        fault = blocked_segment(nav, path)
        if fault is None:
            crossings = surface.crossings_on(path)
            if crossings is None:
                return None
            length = sum(math.dist(a, b) for a, b in zip(path, path[1:]))
            return dict(status="complete", path=path, length=length, crossings=crossings)
        for margin in (1, 2, 4, 8):
            lo = max(0, fault - margin)
            hi = min(len(path) - 1, fault + 1 + margin)
            a, b = path[lo], path[hi]
            local = nav.route(a, b)
            if local["status"] != "complete" or local["length"] > 2.5 * math.dist(a, b) + 3:
                continue
            candidate = [a, *local["path"], b]
            if (
                blocked_segment(nav, candidate) is None
                and surface.crossings_on(candidate) is not None
            ):
                path = [*path[:lo], *candidate, *path[hi + 1 :]]
                break
        else:
            for margin in (1, 2):
                lo = max(0, fault - margin)
                hi = min(len(path) - 1, fault + 1 + margin)
                detour = pavement_detour(surface, nav, path[lo], path[hi])
                if detour:
                    path = [*path[:lo], *detour, *path[hi + 1 :]]
                    break
            else:
                return None
    return None


class BodyGrid(CorridorGrid):
    def link(self, start, end):
        points, fault = super().link(start, end)
        if points is None:
            detour = pavement_detour(self.surface, self.nav, start, end)
            if detour:
                return detour[1:], None
            return points, fault
        path = [start, *points]
        bad = blocked_segment(self.nav, path)
        if bad is None:
            return points, None
        native = self.nav.route(start, end)
        if native["status"] == "complete" and native["length"] <= 2.5 * math.dist(start, end) + 3:
            actual = [start, *native["path"], end]
            if (
                blocked_segment(self.nav, actual) is None
                and self.surface.crossings_on(actual) is not None
            ):
                return actual[1:], None
        detour = pavement_detour(self.surface, self.nav, start, end)
        if detour:
            return detour[1:], None
        return None, 0.5 * (np.asarray(path[bad]) + path[bad + 1])


def seam_links(grid, foot, ports):
    """Propose short links missed by the road-mask ray pass. Verify each in 3D."""
    cells = np.argwhere(foot)
    edges = foot.astype(bool) & ~ndimage.binary_erosion(foot)
    perimeter = np.flatnonzero(edges[tuple(cells.T)])
    starts = grid.components[ports]
    groups = np.unique(grid.components[perimeter], return_counts=True)
    selected = set(starts)
    selected.update(groups[0][np.argsort(groups[1])[-20:]])
    sides = {v: perimeter[grid.components[perimeter] == v][::2] for v in selected}
    trees = {v: cKDTree(grid.xy[indexes]) for v, indexes in sides.items()}
    parent = {v: v for v in selected}

    def root(v):
        while v != parent[v]:
            v = parent[v]
        return v

    candidates = []
    for i, u in enumerate(sorted(selected)):
        for v in sorted(selected)[i + 1 :]:
            ds, ii = trees[v].query(grid.xy[sides[u]], distance_upper_bound=26.0)
            used = set()
            for k in np.argsort(ds):
                if not np.isfinite(ds[k]):
                    break
                a = sides[u][k]
                b = sides[v][ii[k]]
                block = tuple(np.floor((grid.xy[a] + grid.xy[b]) / 10.0).astype(int))
                if block in used:
                    continue
                used.add(block)
                candidates.append((ds[k], u, v, a, b))
                if len(used) >= 36:
                    break
    chords = []
    for _, u, v, a, b in sorted(candidates):
        if root(u) == root(v):
            continue
        direction = grid.xy[b] - grid.xy[a]
        direction = direction / max(0.01, np.linalg.norm(direction))
        for inset in (0.0, 0.85):
            a0 = grid.xy[a] - inset * direction
            b0 = grid.xy[b] + inset * direction
            aid = grid.tree.query(a0)[1]
            bid = grid.tree.query(b0)[1]
            if grid.components[aid] != u or grid.components[bid] != v:
                continue
            ax, ay = grid.xy[aid]
            bx, by = grid.xy[bid]
            levels_a = grid.nav.levels(ax, ay)
            levels_b = grid.nav.levels(bx, by)
            ok = False
            for za in levels_a:
                for zb in levels_b:
                    if abs(za - zb) > 0.7:
                        continue
                    segment = [[ax, ay, za], [bx, by, zb]]
                    if (
                        grid.surface.crossings_on(segment) is not None
                        and blocked_segment(grid.nav, segment) is None
                    ):
                        ok = True
                        break
                if ok:
                    break
            if ok:
                chords.append([*cells[aid], *cells[bid]])
                parent[root(u)] = root(v)
                break
        if root(starts[0]) == root(starts[1]):
            break
    return np.asarray(chords, np.int32).reshape(-1, 4)


def overlay_walking_route(surface, nav, start, end, proposal):
    """Verify the actual body path, including footways absent from polygon flags."""
    if proposal["status"] == "complete":
        path = [start, *proposal["path"], end]
        verified = executable_route(surface, nav, path)
        if verified is not None:
            return verified
    if math.dist(start[:2], end[:2]) > 520:
        return None
    if surface.crossings_on([start, end]) == [] and blocked_segment(nav, [start, end]) is None:
        return dict(status="complete", length=math.dist(start, end), path=[start, end], crossings=[])
    # Local pavement-only detour. Crossing geometry is handled by the normal planner.
    lo = np.minimum(start, end) - [16, 16, 3.5]
    hi = np.maximum(start, end) + [16, 16, 3.5]
    bounds = [*lo, *hi]
    foot, _, _ = source_masks(surface, bounds)
    if not foot.any():
        return None
    grid = CorridorGrid(nav, surface, bounds, foot, np.empty((0, 4), np.int32))
    route = grid.route(start, end, deadline=time.monotonic() + 2.0)
    if route is None:
        return None
    return executable_route(surface, nav, route["path"])


def district_path(surface, nav, start, end):
    distance = math.dist(start[:2], end[:2])
    diagnostic = {"distance": distance}
    if distance > 520:
        return None, dict(diagnostic, reason="outside_district_window")
    # The native walk mesh may suggest a legitimate crossing, even when its
    # strict filter could not connect the sidewalk polygons at either curb.
    raw = nav.route(start, end)
    if raw["status"] == "complete":
        path = [start, *raw["path"], end]
        if surface.crossings_on(path) is not None:
            resolved = executable_route(surface, nav, path)
            if resolved is not None:
                return resolved, dict(diagnostic, reason="verified_native")

    lo = np.minimum(start, end) - [64, 64, 3.5]
    hi = np.maximum(start, end) + [64, 64, 3.5]
    lo[:2] = np.floor(lo[:2] / SPACING) * SPACING
    hi[:2] = np.ceil(hi[:2] / SPACING) * SPACING
    bounds = [*lo, *hi]
    foot, road, labels = source_masks(surface, bounds)
    if not foot.any():
        return None, dict(diagnostic, reason="empty_pavement")
    chords = np.empty((0, 4), np.int32)
    grid = CorridorGrid(nav, surface, bounds, foot, chords)
    ports = [grid.port(p) for p in (start, end)]
    if None in ports:
        return None, dict(diagnostic, reason="endpoint_disconnected")
    if grid.components[ports[0]] != grid.components[ports[1]]:
        choices = crossing_choices(foot, road, labels)
        chords = verified_chords(nav, surface, bounds, choices)
        diagnostic.update(proposedGroups=len(choices), verifiedCrossings=len(chords))
        if len(chords):
            grid = CorridorGrid(nav, surface, bounds, foot, chords)
        if grid.components[ports[0]] != grid.components[ports[1]]:
            extra = seam_links(grid, foot, ports)
            diagnostic["verifiedSeams"] = len(extra)
            if len(extra):
                chords = np.concatenate((chords, extra))
                grid = CorridorGrid(nav, surface, bounds, foot, chords)
            if grid.components[ports[0]] != grid.components[ports[1]]:
                return None, dict(diagnostic, reason="separate_after_crossings")
    trace = []
    raw = grid.route(start, end, deadline=time.monotonic() + 10)
    if raw:
        resolved = executable_route(surface, nav, raw["path"])
        if resolved:
            return resolved, dict(diagnostic, reason="verified_corridor")
    grid = BodyGrid(nav, surface, bounds, foot, chords)
    route = grid.route(
        start, end, deadline=time.monotonic() + 18, max_attempts=36, avoid_radius=1.05, trace=trace
    )
    diagnostic["rejectedLegs"] = trace
    if route is None:
        return None, dict(diagnostic, reason="unverified_geometry")
    resolved = executable_route(surface, nav, route["path"])
    return resolved, dict(
        diagnostic, reason="verified_corridor" if resolved else "blocked_body_step"
    )
