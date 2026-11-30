"""Resolve a missing generic floor only on a source pedestrian face with independent nav support."""

import math
from functools import lru_cache

import numpy as np

from scripts.pilot.world_map_lab.pedestrian_surface import FootSurface
from scripts.pilot.world_map_lab.serve_world_navmesh import movement_step


def supported_height(row, levels, *, bracketed=False, height_step=0.125):
    z = row["referenceZ"]
    if row["floor"] is not None or len(levels) != 1 or not math.isfinite(z):
        return None
    level = float(levels[0])
    if not math.isfinite(level) or abs(level - z) > 0.13:
        return None
    tolerance = 2 * height_step if bracketed else 0.12
    surfaces = [
        s
        for s in (row.get("footpath"), row.get("paving"))
        if s is not None and abs(s - level) <= tolerance
    ]
    if not surfaces or (row.get("road") is not None and abs(row["road"] - level) < 0.25):
        return None
    if row.get("water") is not None and row["water"] >= min(level, min(surfaces)) - 0.05:
        return None
    return min(surfaces, key=lambda h: abs(h - level)) if bracketed else level


class MeshSupportedFootSurface(FootSurface):
    def bind(self, nav):
        self.nav = nav
        self.small_step = lru_cache(maxsize=4096)(self.clear_body)
        self.accepted = 0

    def bracketed_curb(self, x, y, z, mark):
        # A Recast walk level can sit up to two height voxels above a sloping
        # curb. Require actual physical pavement at both ends of this mesh cell.
        base = super()._measure
        span = self.nav.meta["cell"]
        for dx, dy in ((span, 0), (0, span)):
            row = base([x - dx, y - dy, z], [x + dx, y + dy, z], samples=3)
            if row["bodyIntersections"]:
                continue
            ends = [row["profile"][0], row["profile"][-1]]
            if any(
                q["floor"] is None
                or abs(q["floor"] - z) > 0.28
                or not any(
                    q[k] is not None and abs(q[k] - q["floor"]) < 0.08
                    for k in ("footpath", "paving")
                )
                or q["water"] is not None
                and q["water"] >= q["floor"] - 0.05
                for q in ends
            ):
                continue
            a, b = sorted(q["floor"] for q in ends)
            if b - a < self.nav.meta["maxClimb"] and a - 0.035 <= mark <= b + 0.035:
                return True
        return False

    def clear_body(self, x, y, z):
        viable = 0
        for dx, dy in ((0.18, 0), (-0.18, 0), (0, 0.18), (0, -0.18)):
            step = movement_step(self.nav, [x, y, z], [x + dx, y + dy], "walk")
            endpoint = step["position"]
            if (
                step["moved"]
                and math.dist(endpoint[:2], [x + dx, y + dy]) < 0.06
                and abs(endpoint[2] - z) < 0.12
            ):
                viable += 1
        return viable >= 3

    def _measure(self, start, end, *, samples=17):
        raw = super()._measure(start, end, samples=samples)
        if raw["bodyIntersections"] or not any(
            r["floor"] is None and (r["footpath"] is not None or r["paving"] is not None)
            for r in raw["profile"]
        ):
            return raw
        revised = []
        for point, row in zip(np.linspace(start, end, len(raw["profile"])), raw["profile"]):
            if row["floor"] is None and (row["footpath"] is not None or row["paving"] is not None):
                x, y = map(float, point[:2])
                levels = self.nav.levels(x, y)
                level = supported_height(row, levels)
                if level is None and len(levels) == 1:
                    marks = [row[k] for k in ("footpath", "paving") if row[k] is not None]
                    mark = min(marks, key=lambda v: abs(v - levels[0]))
                    if 0.12 < abs(mark - levels[0]) <= 2 * self.nav.meta[
                        "heightStep"
                    ] and self.bracketed_curb(x, y, levels[0], mark):
                        level = supported_height(
                            row, levels, bracketed=True, height_step=self.nav.meta["heightStep"]
                        )
                if level is not None and self.small_step(x, y, levels[0]):
                    row = dict(row, floor=level)
                    self.accepted += 1
            revised.append(row)
        return dict(raw, profile=revised)


class PlannerSupportedFootSurface(FootSurface):
    """Reuse the planner's pavement verdict for marked faces without a generic floor."""

    def _measure(self, start, end, *, samples=17):
        raw = super()._measure(start, end, samples=samples)
        if raw["bodyIntersections"] or not any(
            row["floor"] is None and (row["footpath"] is not None or row["paving"] is not None)
            for row in raw["profile"]
        ):
            return raw
        revised = []
        for point, row in zip(np.linspace(start, end, len(raw["profile"])), raw["profile"]):
            if row["floor"] is None and (row["footpath"] is not None or row["paving"] is not None):
                try:
                    levels = self.road.levels(*point[:2], mode="walk", surface="pavement")
                except OSError:
                    return raw
                level = supported_height(row, levels)
                if level is None:
                    # The pavement endpoint only returns a level if its physical
                    # curb bracket and body clearance pass on the same map.
                    level = supported_height(row, levels, bracketed=True, height_step=self.road.walk_meta["heightStep"])
                if level is not None:
                    row = dict(row, floor=level)
            revised.append(row)
        return dict(raw, profile=revised)
