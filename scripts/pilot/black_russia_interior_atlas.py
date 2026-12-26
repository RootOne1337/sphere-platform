"""Build local, offline inspection graphs from the user's own map files.

Installations and game assets are not bundled. The named selections describe
small QA windows from the older mobile IPL inventory. Exterior selections are
partial and must not be used to infer which building loads an interior.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import deque
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from .black_russia_interior import Walker, WalkMap, digitize
from .black_russia_interior_geometry import placements, read_scene


@dataclass(frozen=True)
class Site:
    source: str
    bounds: tuple
    count: int


_INTERIOR = "Level_Interiors/Level_Interiors.ipl"
# Windows select by position to retain shared props, such as the electrician's
# chairs whose model names have the gas office prefix.
ROOMS = {
    "mine": Site(_INTERIOR, ((512, 500, 996.8), (585, 548, 1000.20)), 22),
    "factory": Site(_INTERIOR, ((-34, -23, 1379.7), (3, 27, 1384.85)), 20),
    "hospital": Site(_INTERIOR, ((1464, 2483, 2499.7), (1540, 2534, 2500.25)), 99),
    "hospital_upper": Site(_INTERIOR, ((1464, 2489, 2504.98), (1491, 2511, 2505.25)), 99),
    "gas": Site(_INTERIOR, ((2601, 2514, 1053.3), (2619, 2538, 1053.85)), 18),
    "electric": Site(_INTERIOR, ((-2481, 349, 1499.8), (-2462, 373, 1500.4)), 18),
}

# UID, legend category, placement source and explicitly inspected models.
# The farm and the three city entrances are exterior approach samples only.
APPROACHES = {
    "farm": (2, 2, "Level_Other/Level_East_1.ipl", "AHouse ATree1 v_oland_07"),
    "factory_outside": (
        1,
        1,
        "Level_Other/Level_North.ipl",
        "ZVD_obj02 ZVD_obj03 ZVD_ter20 ZVD_ter27 ZVD_zd08",
    ),
    "mine_outside": (
        3,
        3,
        "Level_Town/Level_Batyrevo.ipl",
        "mine_strlamps01 mine_terprop01 mine_terprop04 mine_terr_15 mine_zd05 mine_zd06 mine_zd19",
    ),
    "arzamas": (
        20,
        30,
        "Level_Town/Level_Arzamas_S.ipl",
        "Alf_ARZzab10 Arz_terN_24 Arz_terN_43 Arzamasgor_74 Arzamasgor_76 LocCRBoj17_40 Luk43 RoadSign4",
    ),
    "nizhegorodsk": (
        21,
        30,
        "Level_Town/Level_Nizhegorodsk_new.ipl",
        "SM_nn_bld_emb5_a SM_nn_bld_emb5_b SM_nn_land_90 SM_nn_land_98 SM_nn_props_04",
    ),
    "lytkarino": (22, 30, "lvl_south/lytkarino/other.ipl", "LIT_obj_01 LIT_obj_24 SM_Hospital"),
}


def _legend_point(archive: Path, uid: int, category: int) -> np.ndarray:
    with ZipFile(archive) as src:
        entry = src.getinfo("map-legend.json")
        if entry.file_size > 4_000_000 or entry.flag_bits & 1:
            raise ValueError("Unsupported map legend")
        objects = json.loads(src.read(entry))["objects"]
    hits = [r["coords"] for r in objects if r["uid"] == uid and r["legendId"] == category]
    if len(hits) != 1:
        raise ValueError("Missing or ambiguous legend marker")
    xyz = np.asarray(hits[0][:3], float)
    if xyz.shape != (3,) or not (np.abs(xyz) < 4096).all():
        raise ValueError("Invalid legend point")
    return xyz


def selection(name: str, maps: Path, legend: Path | None):
    if name in ROOMS:
        site = ROOMS[name]
        # Both layers use the same set of source models, including floor slabs.
        low, high = np.array(ROOMS["hospital"].bounds if name == "hospital_upper" else site.bounds)
        entries = [
            p
            for p in placements(maps / site.source)
            if (np.array(p.xyz) >= low - [0, 0, 10]).all()
            and (np.array(p.xyz) <= high + [0, 0, 10]).all()
        ]
        if len(entries) != site.count:
            raise ValueError(f"{name}: placement set changed, inspect selection")
        return entries, site.bounds, None
    if name not in APPROACHES or legend is None:
        raise ValueError("Choose a known site and supply the legend for exterior samples")
    uid, category, source, models = APPROACHES[name]
    point = _legend_point(legend, uid, category)
    expected = set(models.split())
    entries = [
        p
        for p in placements(maps / source, 0)
        if p.model in expected and math.dist(p.xyz, point) < 240
    ]
    if {p.model for p in entries} != expected:
        raise ValueError(f"{name}: missing exterior samples")
    low, high = point - [16, 16, 3], point + [16, 16, 3]
    if name == "factory_outside":
        # The legend Z here is over five metres below the sampled ground.
        low[2], high[2] = 42, 46
    return entries, (low.tolist(), high.tolist()), point


def transitions(scene, nav: WalkMap):
    """Report stop pairs at named door leaves, without adding a walking edge."""
    pairs = []
    for p, model in scene:
        if "door" not in p.model.casefold():
            continue
        if len(model.boxes) == 1:
            a, b = model.boxes[0]
        elif len(model.triangles):
            a, b = model.triangles.min((0, 1)), model.triangles.max((0, 1))
        else:
            continue
        size = b - a
        if not (size[2] >= 1.8 and min(size[:2]) <= 0.25 and 0.6 <= max(size[:2]) <= 1.8):
            continue
        center = (a + b) / 2
        center[2] = a[2]
        center = center @ p.axes() + p.xyz
        normal = p.axes()[np.argmin(size[:2])]
        try:
            sides = [nav.nearest(center + normal * d, tolerance=0.4) for d in (-0.95, 0.95)]
        except ValueError:
            continue
        pairs.append({"model": p.model, "threshold": center.round(3).tolist(), "stops": sides})
    return pairs


def bedside_stops(scene, nav: WalkMap):
    """Inspect the matching four-bed CH rooms. Never infer occupancy or bed IDs."""
    beds = []
    for place, model in scene:
        if not place.model.startswith(("SM_L_Room_", "SM_2L_Room_")):
            continue
        for a, b in model.boxes:
            if not np.allclose(b - a, [1.21, 2.01, 0.58], atol=0.05):
                continue
            center = (a + b) / 2
            # Approach from the centre aisle, on the long side of the bed.
            target = center.copy()
            target[0] -= math.copysign(1.25, center[0])
            target[2] = a[2]
            try:
                stop = nav.nearest(target @ place.axes() + place.xyz, tolerance=0.4)
            except ValueError:
                continue
            beds.append(
                {"center": (center @ place.axes() + place.xyz).round(3).tolist(), "stop": stop}
            )
    return beds


def plan_segments(nav: WalkMap, start, end, doors: list[dict]):
    """Propose walks separated by mandatory door observations.

    Breadth-first search is over *candidate* component adjacencies, minimizing
    door count. Never splice across a leaf, floor, or exterior/interior portal.
    The second walk can begin only after observing arrival at the opposite stop.
    """
    source, target = nav.nearest(start), nav.nearest(end)
    labels = nav.components()
    todo = deque([(labels[source], [])])
    seen = {labels[source]}
    while todo:
        current, path = todo.popleft()
        if current == labels[target]:
            break
        for index, door in enumerate(doors):
            a, b = door["stops"]
            if not (
                0 <= a < len(labels)
                and 0 <= b < len(labels)
                and math.dist(nav.xyz[a], nav.xyz[b]) < 2.8
                and abs(nav.xyz[a, 2] - nav.xyz[b, 2]) < 0.5
            ):
                raise ValueError("Invalid stop index")
            if labels[b] == current:
                a, b = b, a
            if labels[a] == current and labels[b] not in seen:
                seen.add(labels[b])
                todo.append((labels[b], path + [(a, b, index)]))
    else:
        raise ValueError("No matching door sequence")
    legs = []
    for before, after, index in path:
        walk = nav.route(nav.xyz[source], nav.xyz[before])
        legs.append({"walk": walk, "inspect_door": index, "reacquire": nav.xyz[after]})
        source = after
    legs.append({"walk": nav.route(nav.xyz[source], nav.xyz[target])})
    return legs


def build(name, collision, maps, *, legend=None, reference=None, walker=Walker()):
    entries, bounds, marker = selection(name, maps, legend)
    scene, fingerprint = read_scene(collision, entries, reference)
    nav = digitize(scene, bounds, walker)
    labels = nav.components()
    report = {
        "format": "sphere.interior.v1",
        "site": name,
        "type": "partial_exterior" if marker is not None else "interior_candidate",
        "scene_fingerprint": fingerprint,
        "reference_bytes_checked": reference is not None,
        "bounds": bounds,
        "walker": asdict(walker),
        "placements": len(entries),
        "boxes": sum(len(m.boxes) for _, m in scene),
        "triangles": sum(len(m.triangles) for _, m in scene),
        "spheres": sum(len(m.spheres) for _, m in scene),
        "components": np.bincount(labels).tolist(),
        "doors": transitions(scene, nav),
        "beds": bedside_stops(scene, nav),
    }
    if marker is not None:
        main = np.flatnonzero(labels == 0)
        cost = np.linalg.norm(nav.xyz[main, :2] - marker[:2], axis=1)
        cost += 2.5 * np.maximum(0, 1.3 - nav.clearance[main])
        stop = int(main[cost.argmin()])
        report["legend"] = marker.tolist()
        report["approach"] = stop
        report["approach_xyz"] = nav.xyz[stop].round(3).tolist()
    report["fingerprint"] = _bundle_id(report)
    return nav, report


def _bundle_id(report):
    payload = {k: v for k, v in report.items() if k != "fingerprint"}
    return sha256(json.dumps(payload, allow_nan=False, sort_keys=True).encode()).hexdigest()


def load_bundle(base: Path) -> tuple[WalkMap, dict]:
    """Load a locally generated pair, rejecting stale site or grid metadata."""
    report = json.loads(base.with_suffix(".json").read_bytes())
    with np.load(base.with_suffix(".npz"), allow_pickle=False) as arrays:
        if (
            report.get("format") != "sphere.interior.v1"
            or _bundle_id(report) != report.get("fingerprint")
            or str(arrays["fingerprint"]) != report["fingerprint"]
        ):
            raise ValueError("Mismatched graph and metadata")
        nav = WalkMap(arrays["xyz"], arrays["links"], arrays["clearance"], float(arrays["cell"]))
    n = len(nav.xyz)
    if (
        not n
        or n != sum(report["components"])
        or nav.cell != report["walker"]["cell"]
        or nav.xyz.shape != (n, 3)
        or nav.links.shape != (n, 8)
        or nav.clearance.shape != (n,)
        or not np.isfinite(nav.xyz).all()
        or not np.isfinite(nav.clearance).all()
        or nav.links.dtype.kind != "i"
        or np.any((nav.links < -1) | (nav.links >= n))
    ):
        raise ValueError("Invalid walking graph")
    return nav, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", choices=(*ROOMS, *APPROACHES))
    parser.add_argument("--collision", type=Path, required=True, help="Plain br_collision.bpc ZIP")
    parser.add_argument("--maps", type=Path, required=True, help="Legacy data/maps directory")
    parser.add_argument(
        "--reference", type=Path, required=True, help="Matching legacy collision directory"
    )
    parser.add_argument("--legend", type=Path, help="Client map legend ZIP for exterior samples")
    parser.add_argument("--out", type=Path, required=True, help="Local derived data directory")
    parser.add_argument("--cell", type=float, default=Walker.cell)
    parser.add_argument("--radius", type=float, default=Walker.radius)
    args = parser.parse_args()
    nav, report = build(
        args.site,
        args.collision,
        args.maps,
        legend=args.legend,
        reference=args.reference,
        walker=Walker(cell=args.cell, radius=args.radius),
    )
    args.out.mkdir(parents=True, exist_ok=True)
    base = args.out / args.site
    np.savez_compressed(
        base.with_suffix(".npz"),
        xyz=nav.xyz,
        links=nav.links,
        clearance=nav.clearance,
        cell=nav.cell,
        fingerprint=report["fingerprint"],
    )
    base.with_suffix(".json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(
        f"{args.site} | {len(nav.xyz)} nodes | {len(report['components'])} components | "
        f"{len(report['doors'])} door candidates | {len(report['beds'])} bedside stops"
    )


if __name__ == "__main__":
    main()
