"""Bake the reviewed Ariane pedestrian surfaces from active exterior placements and original UVs."""

import argparse
from collections import Counter, defaultdict
from io import BytesIO
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import numpy as np

from scripts.pilot.world_map_lab.ariane_geometry import instance_parts, model_types
from scripts.pilot.world_map_lab.collect_ariane_nav_geometry import FOOT, put
from scripts.pilot.world_map_lab.index_ariane_world import inventory
from scripts.pilot.world_map_lab.project_ariane_roads import load_local_adapter
from scripts.pilot.world_map_lab.render_ariane_world import Textures
from scripts.pilot.world_map_lab.world_navmesh import checksum

# Keep the legacy chunk ordering so the same source release reproduces the verified binary.
BASE = frozenset(
    "arzpark_brick7 arzpark_brick6 arzpark_brick5 arzpark_brick2 arzpark_tile2 "
    "arzpark_tile3 arzpark_tile4 arzbrusch1 srd_bruschatka2 lf_arztrot1 lf_arztrot2 "
    "rsn_ql_paving_0002 nbt_trt1_a889".split()
)
MIXED = {"arzpark_grav1", "nbt_grvl1_bl_a889"}
GROUND = (
    {"arzpark_brick1", "srd_b4", "pavement-small-kerb"},
    {"arzpark_brick3", "arzpark_drain1", "arzpark_mrbl1", "nbt_grvl1_a889"} | MIXED,
    {"yt_stairs1_a889", "lf_arzcurb1"},
    {"lf_newstairs"},
)


def clip_u(polygon, bound, sign):
    clipped = []
    for i, a in enumerate(polygon):
        b = polygon[(i + 1) % len(polygon)]
        inside = (a[3] - bound) * sign >= 0
        if inside:
            clipped.append(a)
        if inside != ((b[3] - bound) * sign >= 0):
            clipped.append(a + (b - a) * ((bound - a[3]) / (b[3] - a[3])))
    return clipped


def gravel_faces(triangle, uv, band):
    """Clip repeating columns in original texture coordinates before transforming to the world."""
    u = uv[:, 0]
    if not np.isfinite(u).all() or np.ptp(u) > 64:
        return []
    polygon = list(np.column_stack((triangle, u)))
    faces = []
    for repeat in range(math.floor(u.min()), math.floor(u.max()) + 1):
        p = clip_u(clip_u(polygon, repeat + band[0], 1), repeat + band[1], -1)
        faces.extend([p[0][:3], p[i][:3], p[i + 1][:3]] for i in range(1, len(p) - 1))
    return faces


def gravel_band(texture):
    if texture is None:
        return None
    rgb = texture[:, :, :3].astype(float)
    green = (rgb[:, :, 1] - rgb[:, :, 0] > 4) & (rgb[:, :, 1] - rgb[:, :, 2] > 5)
    end = texture.shape[1] - 1
    begin = end
    while begin > 0 and green[:, begin - 1].mean() < 0.035:
        begin -= 1
    if (end - begin) / texture.shape[1] < 0.12:
        return None
    return (begin + 1) / texture.shape[1], end / texture.shape[1]


def build(source, world, adapter, destination):
    if destination.suffix.lower() != ".bin":
        raise ValueError("Expected a .bin overlay destination")
    meta = json.loads((world / "geometry.json").read_bytes())
    revision = inventory(source, "black-russia-ariane")["placement_revision"]
    base_hash = checksum(world / "world-geometry.bin")
    if revision != meta["placementRevision"] or base_hash != meta["geometrySha256"]:
        raise ValueError("The source revision or geometry differs from the navigation build")
    geo = load_local_adapter(source, adapter)
    placements = defaultdict(list)
    for item in geo.active_exterior():
        placements[item.name].append(item)
    packs = geo.definition_dicts(source)
    types = model_types(source)
    textures = Textures(source, geo, texture_size=128, pack_cache=8)
    folder = source / "models/img"
    entries = geo.index_files(
        sorted(folder.glob("br_models_*.img")) + [folder / "br_terrain_models.img"]
    )
    base = BASE.difference(meta["surfaceMaterials"])
    stages = {material: stage for stage, names in enumerate(GROUND, 1) for material in names}
    names = base | stages.keys()
    matcher = re.compile(b"|".join(key.encode("ascii") for key in sorted(names)), re.I)
    parts = [BytesIO() for _ in range(1 + len(GROUND))]
    by_material = Counter()
    counts = Counter()
    bands = {}
    for entry, _ in sorted(entries.items(), key=lambda pair: pair[1][:2]):
        model = entry.removesuffix(".dff")
        if model not in placements:
            continue
        blob = geo.read_entry(entries, entry)
        if not matcher.search(blob):
            continue
        for vertices, mesh in instance_parts(blob, types[model]):
            keys = [m.textures[0].name.lower() if m.textures else "" for m in mesh.materials]
            uv = np.asarray(mesh.uv_layers[0]) if mesh.uv_layers else None
            grouped = defaultdict(list)
            for face in mesh.triangles:
                if not 0 <= face.material < len(keys):
                    continue
                key = keys[face.material]
                if key not in names:
                    continue
                ids = [face.a, face.b, face.c]
                if key in base:
                    grouped[""].append(vertices[ids])
                    by_material[key] += len(placements[model])
                elif key in MIXED:
                    if uv is None or len(uv) != len(vertices):
                        continue
                    pack = packs.get(model, "")
                    ident = pack + "/" + key
                    if ident not in bands:
                        bands[ident] = gravel_band(textures.find(pack, key))
                    if bands[ident]:
                        grouped[key].extend(gravel_faces(vertices[ids], uv[ids], bands[ident]))
                else:
                    grouped[key].append(vertices[ids])
            for key, faces in grouped.items():
                if not faces:
                    continue
                triangles = np.asarray(faces)
                for item in placements[model]:
                    xyz = (
                        geo.ariane_rotation(item.quat)
                        .apply(triangles.reshape(-1, 3))
                        .reshape(-1, 3, 3)
                        + item.position
                    )
                    if key:
                        normal = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
                        xyz = xyz[np.abs(normal[:, 2]) > 0.85 * np.linalg.norm(normal, axis=1)]
                        by_material[key] += len(xyz)
                    put(parts[stages[key] if key else 0], FOOT, xyz, counts)
    if not counts[FOOT] or sum(by_material.values()) != counts[FOOT]:
        raise ValueError("Empty or inconsistent pedestrian geometry")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as staging:
        binary = Path(staging) / destination.name
        with binary.open("wb") as stream:
            stream.write(b"BRGEO1\0\0")
            for chunk in parts:
                stream.write(chunk.getbuffer())
        info = dict(
            revision=revision,
            baseGeometrySHA256=base_hash,
            sha256=checksum(binary),
            faces=counts[FOOT],
            bytes=binary.stat().st_size,
            materials=dict(by_material),
            uvBands=bands,
        )
        manifest = binary.with_suffix(".json")
        manifest.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf8")
        binary.replace(destination)
        manifest.replace(destination.with_suffix(".json"))
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("source", "world", "adapter", "destination"):
        parser.add_argument(arg, type=Path)
    opts = parser.parse_args()
    print(
        json.dumps(
            build(opts.source, opts.world, opts.adapter, opts.destination), ensure_ascii=False
        )
    )
