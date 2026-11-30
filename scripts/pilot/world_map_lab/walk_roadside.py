"""Route over source footways, transverse crossings and dry ground beside a road."""

import math
from itertools import groupby

import cv2
import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from scripts.pilot.world_map_lab.pedestrian_corridor import SPACING, source_masks
from scripts.pilot.world_map_lab.pedestrian_crossing import (
    on_verified_samples,
    pavement_seam,
    surface_kind,
    transverse,
    walk_surface_profile,
)
from scripts.pilot.world_map_lab.pedestrian_clearance import continuous_floor
from scripts.pilot.world_map_lab.serve_world_navmesh import movement_step
from scripts.pilot.world_map_lab.world_navmesh import TILE, FLOATS

# The pilot permits a narrow off-carriageway strip, with support for the whole body.
VERGE_WIDTH = 2.5
BODY_RADIUS = 0.5
ENTRY_SPAN = 6.0


def road_faces(surface, bounds):
    l, b, zlow, r, t, zhigh = bounds
    ox, oy = surface.origin
    chunks = set()
    for x in range(math.floor((l - ox) / TILE), 1 + math.floor((r - ox) / TILE)):
        for y in range(math.floor((oy - t) / TILE), 1 + math.floor((oy - b) / TILE)):
            chunks.update(surface.index.get((x, y), ()))
    parts = []
    for i in chunks:
        offset, n, kind, zmin, zmax = surface.chunks[i]
        if kind != 3 or zmax < zlow or zmin > zhigh:
            continue
        tri = np.ndarray((n, 3, 3), "<f4", surface.data, offset)
        lo, hi = tri.min(1), tri.max(1)
        keep = (
            (lo[:, 0] <= r)
            & (hi[:, 0] >= l)
            & (lo[:, 1] <= t)
            & (hi[:, 1] >= b)
            & (lo[:, 2] <= zhigh)
            & (hi[:, 2] >= zlow)
        )
        if keep.any():
            parts.append(tri[keep])
    return np.concatenate(parts).astype(float) if parts else np.empty((0, 3, 3))


class RoadEdges:
    def __init__(self, faces):
        self.faces = faces
        self.lo = faces.min(1)
        self.hi = faces.max(1)

    def distance(self, p):
        """Exact nearest point on a road triangle at the walking level."""
        x, y, z = p
        radius = VERGE_WIDTH + ENTRY_SPAN
        keep = (
            (self.lo[:, 0] <= x + radius)
            & (self.hi[:, 0] >= x - radius)
            & (self.lo[:, 1] <= y + radius)
            & (self.hi[:, 1] >= y - radius)
            & (self.lo[:, 2] <= z + 0.45)
            & (self.hi[:, 2] >= z - 0.45)
        )
        tri = self.faces[keep]
        if not len(tri):
            return math.inf
        a, b, c = tri.transpose(1, 0, 2)
        ab = b - a
        ac = c - a
        den = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
        ok = abs(den) > 1e-8
        safe = np.where(ok, den, 1)
        u = ((x - a[:, 0]) * ac[:, 1] - (y - a[:, 1]) * ac[:, 0]) / safe
        v = (ab[:, 0] * (y - a[:, 1]) - ab[:, 1] * (x - a[:, 0])) / safe
        if np.any(
            ok
            & (u >= 0)
            & (v >= 0)
            & (u + v <= 1)
            & (np.abs(a[:, 2] + ab[:, 2] * u + ac[:, 2] * v - z) < 0.4)
        ):
            return 0.0
        ends = np.roll(tri, -1, axis=1)
        axis = ends - tri
        t = np.clip(
            np.sum((np.array([x, y]) - tri[:, :, :2]) * axis[:, :, :2], axis=2)
            / np.maximum(np.sum(axis[:, :, :2] ** 2, axis=2), 1e-9),
            0,
            1,
        )
        closest = tri + t[:, :, None] * axis
        distance = np.linalg.norm(closest[:, :, :2] - [x, y], axis=2)
        return float(np.min(np.where(abs(closest[:, :, 2] - z) < 0.4, distance, np.inf)))


def motion_fault(surface, nav, start, end, route):
    """Recheck actual Detour body positions, including ground height between waypoints."""
    path = [start, *route["path"], end]
    strips = {
        k: [np.asarray(s["path"]) for s in route.get(k, [])] for k in ("shoulders", "crossings")
    }
    for stride in (0.29, 0.43):
        body = start
        for a, b in zip(path, path[1:]):
            length = math.dist(a[:2], b[:2])
            if length < 0.001:
                continue
            direction = (np.asarray(b) - a) / length
            for desired in np.linspace(a, b, math.ceil(length / stride) + 1)[1:]:
                body = movement_step(nav, body, desired[:2], "walk")["position"]
                if math.dist(body[:2], desired[:2]) > 0.22 or abs(body[2] - desired[2]) > 0.45:
                    return "body_blocked", list(body)
                if stride == 0.43:
                    continue
                row = surface._measure(body, body, samples=1)["profile"][0]
                kind = surface_kind(row)
                if kind is None or not continuous_floor({"profile": [row]}):
                    seam = pavement_seam(np.asarray(body), direction, row, surface._measure)
                    if seam is not None:
                        row = seam
                        kind = surface_kind(row)
                if not continuous_floor({"profile": [row]}):
                    return "missing_dry_floor", list(body)
                if kind == "pavement":
                    continue
                sections = strips["crossings"] if kind == "road" else strips["shoulders"]
                if not on_verified_samples(body, sections):
                    return "uncovered_body_sample", list(body)
    return None


def verify(surface, nav, path, roadside):
    """Check body motion and exact source samples in order. Return traversed intervals."""
    if len(path) < 2:
        return None, ("empty_path", path[0] if path else [0, 0, 0])
    records = []
    current = path[0]
    for a, b in zip(path, path[1:]):
        a, b = np.asarray(a), np.asarray(b)
        length = math.dist(a[:2], b[:2])
        if length < 0.001:
            continue
        for xy in np.linspace(a[:2], b[:2], math.ceil(length / 0.45) + 1)[1:]:
            step = movement_step(nav, current, xy, "walk")
            current = step["position"]
            if math.dist(current[:2], xy) > 0.22:
                return None, ("body_blocked", [*xy, current[2]])
        if abs(current[2] - b[2]) > 0.45:
            return None, ("wrong_deck", b.tolist())
        count = 1 + max(2, math.ceil(length / 0.16))
        data = walk_surface_profile(a, b, surface._measure, samples=count)
        if data["bodyIntersections"]:
            at = np.clip((data["blockedFrom"] or 0) / length, 0, 1)
            return None, ("body_intersection", (a + at * (b - a)).tolist())
        normal = (b - a)[:2] / length
        side = np.r_[-normal[1], normal[0], 0.0] * BODY_RADIUS
        for p, row in zip(np.linspace(a, b, len(data["profile"])), data["profile"]):
            if not continuous_floor({"profile": [row]}):
                return None, ("missing_dry_floor", p.tolist())
            kind = surface_kind(row)
            if kind is None:
                if roadside is None:
                    return None, ("missing_footway", p.tolist())
                dist = roadside.distance(p)
                if dist > VERGE_WIDTH + ENTRY_SPAN:
                    return None, ("too_far_from_road_edge", p.tolist())
                kind = "shoulder"
            else:
                dist = None
            records.append((kind, p, side, dist))
    if not records or records[0][0] != "pavement" or records[-1][0] != "pavement":
        return None, (
            "no_pavement_landing",
            path[0] if not records or records[0][0] != "pavement" else path[-1],
        )
    runs = [(k, list(g)) for k, g in groupby(records, key=lambda v: v[0])]
    crossings = []
    shoulders = []
    for idx, (kind, group) in enumerate(runs):
        if kind == "road":
            section = np.array(
                [runs[idx - 1][1][-1][1], *[v[1] for v in group], runs[idx + 1][1][0][1]]
            )
            if not transverse(section, surface._measure):
                return None, ("unverified_crossing", section[len(section) // 2].tolist())
            crossings.append(
                dict(entry=section[0].tolist(), exit=section[-1].tolist(), path=section.tolist())
            )
        if kind != "shoulder":
            continue
        close_start = idx > 0 and runs[idx - 1][0] == "road"
        close_end = idx + 1 < len(runs) and runs[idx + 1][0] == "road"
        inside = [j for j, v in enumerate(group) if v[3] <= VERGE_WIDTH]
        if not inside:
            return None, ("no_continuous_shoulder", group[len(group) // 2][1].tolist())
        for pos, (_, p, side, dist) in enumerate(group):
            if dist > VERGE_WIDTH:
                if pos < inside[0] and runs[idx - 1][0] == "pavement":
                    approach = group[: inside[0] + 1]
                elif pos > inside[-1] and runs[idx + 1][0] == "pavement":
                    approach = group[inside[-1] :][::-1]
                else:
                    return None, ("too_far_from_road_edge", p.tolist())
                walked = sum(math.dist(a[1], b[1]) for a, b in zip(approach, approach[1:]))
                toward_road = approach[0][3] - approach[-1][3]
                if walked > ENTRY_SPAN or toward_road < 0.70 * walked:
                    return None, ("unverified_shoulder_approach", p.tolist())
            at_crossing = (close_start and math.dist(p, group[0][1]) <= 0.90) or (
                close_end and math.dist(p, group[-1][1]) <= 0.90
            )
            if dist < BODY_RADIUS and not at_crossing:
                return None, ("too_close_to_lane", p.tolist())
            width = surface._measure(p - side, p + side, samples=5)
            if width["bodyIntersections"] or not continuous_floor(width):
                return None, ("no_shoulder_width", p.tolist())
            if not at_crossing and any(surface_kind(v) == "road" for v in width["profile"]):
                return None, ("road_under_body", p.tolist())
        shoulders.append(
            dict(
                entry=group[0][1].tolist(),
                exit=group[-1][1].tolist(),
                path=[v[1].tolist() for v in group],
            )
        )
    result = dict(
        status="complete",
        path=np.asarray(path).tolist(),
        length=sum(math.dist(a, b) for a, b in zip(path, path[1:])),
        crossings=crossings,
        shoulders=shoulders,
    )
    fault = motion_fault(surface, nav, path[0], path[-1], result)
    return (None, fault) if fault else (result, None)


class WalkField:
    def __init__(self, surface, nav, start, end, margin, spacing=SPACING):
        self.surface = surface
        self.nav = nav
        self.start = start
        self.end = end
        self.spacing = spacing
        lo = np.minimum(start, end) - [margin, margin, 5]
        hi = np.maximum(start, end) + [margin, margin, 5]
        lo[:2] = np.floor(lo[:2] / spacing) * spacing
        hi[:2] = np.ceil(hi[:2] / spacing) * spacing
        self.origin = lo[:2]
        bounds = [*lo, *hi]
        self.foot, self.road, _ = source_masks(surface, bounds, oversample=4, spacing=spacing)
        self.foot = self.foot.astype(bool)
        self.road = self.road.astype(bool)
        self.edges = RoadEdges(road_faces(surface, bounds))
        road_dist = (
            ndimage.distance_transform_edt(~self.road) * spacing
            if self.road.any()
            else np.full(self.road.shape, np.inf)
        )
        access = ndimage.distance_transform_edt(~self.foot) * spacing
        self.verge = (
            (road_dist > 0)
            & (
                (road_dist <= VERGE_WIDTH + 0.25)
                | ((road_dist <= VERGE_WIDTH + ENTRY_SPAN) & (access <= ENTRY_SPAN))
            )
            & ~self.foot
        )
        self.road_dist = road_dist
        self.z = np.full(self.foot.shape, np.nan, np.float32)
        mean = (start[2] + end[2]) / 2
        buf = np.empty(64, np.float32)
        ptr = buf.ctypes.data_as(FLOATS)
        rows, cols = np.nonzero(self.foot | self.road | self.verge)
        xs = (self.origin[0] + spacing * cols).tolist()
        ys = (self.origin[1] + spacing * rows).tolist()
        query_levels, handle = nav.dll.query_levels, nav.handle
        for row, col, x, y in zip(rows.tolist(), cols.tolist(), xs, ys):
            count = query_levels(handle, x, y, ptr, len(buf))
            if count > 0:
                v = buf[0] if count == 1 else min(buf[:count], key=lambda h: abs(h - mean))
                if lo[2] <= v <= hi[2]:
                    self.z[row, col] = v
        self.last = {}

    def crossing_spans(self, land):
        """Propose straight curb-to-curb chords. Every accepted road crossing is checked in 3D."""
        road = self.road & ~self.foot & np.isfinite(self.z)
        curb = np.argwhere(land & ndimage.binary_dilation(road, np.ones((3, 3), bool)))
        chords = []
        for dy, dx in ((1, 0), (0, 1), (1, 1), (1, -1), (1, 2), (1, -2), (2, 1), (2, -1)):
            step = np.array([dy, dx]) / max(abs(dy), abs(dx))
            starts = curb
            previous = starts
            for k in range(1, 1 + int(22 / (self.spacing * np.linalg.norm(step)))):
                if not len(starts):
                    break
                next_rc = starts + np.rint(k * step).astype(int)
                keep = (next_rc >= 0).all(axis=1) & (next_rc < self.z.shape).all(axis=1)
                starts, previous, next_rc = starts[keep], previous[keep], next_rc[keep]
                keep = np.abs(self.z[tuple(next_rc.T)] - self.z[tuple(previous.T)]) < 0.43
                starts, next_rc = starts[keep], next_rc[keep]
                if k >= 3:
                    landed = land[tuple(next_rc.T)]
                    if landed.any():
                        chords.append(np.column_stack((starts[landed], next_rc[landed])))
                keep = road[tuple(next_rc.T)]
                starts, previous = starts[keep], next_rc[keep]
        return np.concatenate(chords) if chords else np.empty((0, 4), dtype=int)

    def route(self, allow_shoulder, attempts, *, straight_crossings=False):
        spacing = self.spacing
        mask = np.isfinite(self.z) & (
            self.foot | self.road | (self.verge if allow_shoulder else False)
        )
        if straight_crossings:
            mask &= ~self.road | self.foot
            spans = self.crossing_spans(mask)
        margin = ndimage.distance_transform_edt(self.foot)
        shoulder_cost = (
            4.5
            + 4 * np.maximum(0, self.road_dist - VERGE_WIDTH)
            + 4 * np.maximum(0, 1.1 - self.road_dist)
        )
        weights = np.where(
            self.foot, 1 + 0.32 / np.maximum(0.25, margin), np.where(self.road, 10, shoulder_cost)
        )
        attract = ndimage.distance_transform_edt(self.road)
        gy, gx = np.gradient(ndimage.gaussian_filter(attract, 1.0))
        grad = np.maximum(np.hypot(gx, gy), 0.01)
        gx /= grad
        gy /= grad
        h, w = mask.shape
        failures = []
        for attempt in range(attempts):
            cells = np.argwhere(mask)
            if not len(cells):
                break
            ids = np.full(mask.shape, -1, np.int32)
            ids[tuple(cells.T)] = np.arange(len(cells))
            tree = cKDTree(self.origin + spacing * cells[:, ::-1])
            ds, ports = tree.query(np.array([self.start[:2], self.end[:2]]))
            if max(ds) > 1.6:
                self.last = dict(
                    reason="no_supported_endpoint",
                    point=self.start if ds[0] > ds[1] else self.end,
                    failures=failures,
                )
                return None
            ii = []
            jj = []
            cc = []
            for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
                r, c = cells.T
                near = (r + dy < h) & (c + dx >= 0) & (c + dx < w)
                r, c = r[near], c[near]
                rr, ccc = r + dy, c + dx
                ok = (
                    mask[rr, ccc]
                    & mask[r, ccc]
                    & mask[rr, c]
                    & (np.abs(self.z[r, c] - self.z[rr, ccc]) < 0.43)
                )
                if straight_crossings:
                    # Outside the shoulder strip one may approach it from a
                    # footway, but cannot use the access strip as a parallel lane.
                    access = (
                        ~self.foot[r, c]
                        & ~self.foot[rr, ccc]
                        & (np.minimum(self.road_dist[r, c], self.road_dist[rr, ccc]) > VERGE_WIDTH)
                    )
                    change = np.abs(self.road_dist[r, c] - self.road_dist[rr, ccc])
                    ok &= ~access | (change >= 0.60 * spacing * math.hypot(dx, dy))
                r, c, rr, ccc = (v[ok] for v in (r, c, rr, ccc))
                size = math.hypot(dx, dy)
                angle = abs(gx[r, c] * dx + gy[r, c] * dy) / size
                cost = size * spacing * (weights[r, c] + weights[rr, ccc]) / 2
                cost *= 1 + np.where(
                    self.road[r, c] & ~self.foot[r, c], 1.4 * (1 - np.minimum(1, angle)), 0
                )
                ii.append(ids[r, c])
                jj.append(ids[rr, ccc])
                cc.append(cost)
            i, j, v = map(np.concatenate, (ii, jj, cc))
            if straight_crossings and len(spans):
                r, c, rr, cc = spans.T
                keep = mask[r, c] & mask[rr, cc]
                i = np.r_[i, ids[r[keep], c[keep]]]
                j = np.r_[j, ids[rr[keep], cc[keep]]]
                v = np.r_[v, spacing * 9 * np.hypot(rr[keep] - r[keep], cc[keep] - c[keep])]
            graph = sparse.coo_matrix(
                (np.r_[v, v], (np.r_[i, j], np.r_[j, i])), shape=(len(cells),) * 2
            ).tocsr()
            distances, parents = dijkstra(graph, indices=ports[0], return_predecessors=True)
            if not np.isfinite(distances[ports[1]]):
                reachable = cells[np.isfinite(distances)]
                distance_to, nearest = cKDTree(reachable).query(cells[ports[1]])
                rc = reachable[nearest]
                pt = [*(self.origin + spacing * rc[::-1]), float(self.z[tuple(rc)])]
                self.last = dict(
                    reason="disconnected_in_window",
                    point=pt,
                    closestToGoalM=float(distance_to * spacing),
                    failures=failures,
                )
                return None
            seq = [int(ports[1])]
            while seq[-1] != ports[0]:
                seq.append(int(parents[seq[-1]]))
            rc = cells[seq[::-1]]
            xy = self.origin + spacing * rc[:, ::-1]
            # Reduce the raster staircase, then resolve native height every few metres along slopes.
            simple = cv2.approxPolyDP(xy.astype(np.float32), 0.28, False).reshape(-1, 2)
            guide = [self.start]
            for a, b in zip(simple, simple[1:]):
                for pos in np.linspace(a, b, max(2, math.ceil(math.dist(a, b) / 4) + 1))[:-1]:
                    levels = self.nav.levels(*pos)
                    if levels:
                        guide.append(
                            [*pos.tolist(), min(levels, key=lambda q: abs(q - guide[-1][2]))]
                        )
            if len(simple):
                pos = simple[-1]
                levels = self.nav.levels(*pos)
                if levels:
                    guide.append([*pos.tolist(), min(levels, key=lambda q: abs(q - guide[-1][2]))])
            guide.append(self.end)
            answer, error = verify(
                self.surface, self.nav, guide, self.edges if allow_shoulder else None
            )
            if answer:
                return answer
            reason, point = error
            point = np.asarray(point, float)
            failures.append(dict(reason=reason, point=point.tolist()))
            px, py = np.rint((point[:2] - self.origin) / spacing).astype(int)
            if (
                straight_crossings
                and reason
                in (
                    "too_close_to_lane",
                    "road_under_body",
                    "too_far_from_road_edge",
                    "missing_dry_floor",
                )
                and 0 <= py < h
                and 0 <= px < w
            ):
                # Reject the same unsafe strip along this curb in one pass. A
                # point-sized cut otherwise moves the same error one cell along.
                rows, cols = np.ogrid[:h, :w]
                nearby = ((rows - py) ** 2 + (cols - px) ** 2) * spacing**2 < 24**2
                band = (self.road_dist <= self.road_dist[py, px] + spacing) & (
                    self.road_dist >= max(0.0, self.road_dist[py, px] - spacing)
                )
                if reason in ("too_far_from_road_edge", "missing_dry_floor"):
                    band = nearby & (((rows - py) ** 2 + (cols - px) ** 2) * spacing**2 < 7**2)
                for r, c in np.argwhere(nearby & band & mask):
                    p = np.r_[self.origin + spacing * np.array([c, r]), self.z[r, c]]
                    sample = self.surface._measure(p, p, samples=1)["profile"][0]
                    if reason == "missing_dry_floor":
                        invalid = not continuous_floor({"profile": [sample]})
                    elif reason == "too_far_from_road_edge":
                        invalid = (
                            surface_kind(sample) is None
                            and self.edges.distance(p) > VERGE_WIDTH + ENTRY_SPAN
                        )
                    else:
                        invalid = (
                            surface_kind(sample) is None
                            and self.edges.distance(p) <= BODY_RADIUS + 0.20
                        )
                    if invalid:
                        mask[r, c] = False
            if straight_crossings and len(spans):
                a, b = spans[:, :2], spans[:, 2:]
                direction = b - a
                t = np.clip(
                    np.sum(([py, px] - a) * direction, axis=1)
                    / np.sum(direction * direction, axis=1),
                    0,
                    1,
                )
                distance = np.linalg.norm(a + t[:, None] * direction - [py, px], axis=1)
                clearance = 2.5 if reason == "unverified_crossing" else spacing
                spans = spans[distance * spacing > clearance]
            rad = 1 if reason != "unverified_crossing" else 5
            for y in range(max(py - rad, 0), min(py + rad + 1, h)):
                for x in range(max(px - rad, 0), min(px + rad + 1, w)):
                    if (y - py) ** 2 + (x - px) ** 2 <= rad**2:
                        mask[y, x] = False
            self.last = dict(reason=reason, point=point.tolist(), failures=failures)
        return None


def roadside_detour(surface, nav, start, end):
    from scripts.pilot.world_map_lab.district_pavement import district_path

    if math.dist(start[:2], end[:2]) > 520:
        return None, {"reason": "outside_district_window"}
    trace = {}
    # Keep both endpoint coordinates fixed across alternate searches.
    fields = []
    for margin, spacing in ((90, SPACING), (150, 0.48)):
        field = WalkField(surface, nav, start, end, margin, spacing)
        fields.append(field)
        result = field.route(False, 12)
        if result is not None:
            return result, dict(trace, selected="pavement")
        trace["pavement" + str(margin)] = field.last
    result, district = district_path(surface, nav, start, end)
    trace["district"] = district
    if result is not None and motion_fault(surface, nav, start, end, result) is None:
        return result, dict(trace, selected="district")
    # Start off-carriageway detours with explicit, transverse curb-to-curb chords.
    # Pavement-only searches above retain first choice of a connected footway.
    field = fields[-1]
    result = field.route(True, 24, straight_crossings=True)
    if result is not None:
        return result, dict(trace, selected="shoulder" if result["shoulders"] else "pavement")
    trace["straightCrossings150"] = field.last
    for field in fields:
        result = field.route(True, 14)
        if result is not None:
            return result, dict(trace, selected="shoulder" if result["shoulders"] else "pavement")
        trace["shoulder" + str(field.spacing)] = field.last
    field = WalkField(surface, nav, start, end, 320, SPACING)
    result = field.route(True, 24, straight_crossings=True)
    if result is not None:
        return result, dict(trace, selected="shoulder" if result["shoulders"] else "pavement")
    trace["straightCrossings320"] = field.last
    return None, trace
