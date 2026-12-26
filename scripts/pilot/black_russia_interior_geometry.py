"""Read bounded, plain collision records and explicit placements for offline path QA.

This importer only supports CLST/CED2 and text IPL instances with an upright
quaternion. A model's local origin, a legend blip and a portal are three
different things. Neither unplaced instances nor portals are inferred here.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

import numpy as np


@dataclass(frozen=True)
class Placement:
    model: str
    area: int
    xyz: tuple[float, float, float]
    quat: tuple[float, float, float, float]

    def axes(self) -> np.ndarray:
        x, y, z, w = self.quat
        if not all(math.isfinite(v) and abs(v) < 100_000 for v in self.xyz):
            raise ValueError(f"{self.model}: invalid position")
        if not math.isclose(math.hypot(*self.quat), 1.0, abs_tol=0.001) or abs(x) + abs(y) > 1e-6:
            raise ValueError(f"{self.model}: expected upright unit IPL quaternion")
        # Inverse of the stored rotation, matching the exterior placement convention.
        angle = -2 * math.atan2(z, w)
        c, s = math.cos(angle), math.sin(angle)
        return np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])


def placements(path: Path, area: int = 1) -> list[Placement]:
    """Collect high detail INST entries. LOD links use unfiltered row indices."""
    entries = []
    lods = set()
    inside = False
    with path.open(encoding="utf-8-sig") as src:
        for i, line in enumerate(src, 1):
            line = line.partition("#")[0].partition("//")[0].strip()
            if line.casefold() in {"inst", "end"}:
                inside = line.casefold() == "inst"
            elif inside and line:
                fields = [s.strip() for s in line.split(",")]
                if len(fields) != 11 or not fields[0].isdigit() or not fields[1]:
                    raise ValueError(f"Bad INST record at {path.name} line {i}")
                values = tuple(map(float, fields[3:10]))
                if not all(math.isfinite(v) and abs(v) < 100_000 for v in values):
                    raise ValueError(f"Bad placement at {path.name} line {i}")
                entries.append(Placement(fields[1], int(fields[2]), values[:3], values[3:]))
                lod = int(fields[10])
                if lod != -1:
                    lods.add(lod)
    if inside or any(k < 0 or k >= len(entries) for k in lods):
        raise ValueError(f"Incomplete or invalid INST section in {path.name}")
    return [p for i, p in enumerate(entries) if p.area == area and i not in lods]


@dataclass(frozen=True)
class Collision:
    name: str
    boxes: np.ndarray
    spheres: np.ndarray
    triangles: np.ndarray


def read_collision(data: bytes) -> Collision:
    """Parse local coordinates. Face-group metadata is *not* packed vertex data."""
    if len(data) < 120 or len(data) > 4_000_000 or data[:4] != b"CLST" or data[28:32] != b"CED2":
        raise ValueError("Unsupported CLST/CED2 record")
    if struct.unpack_from("<I", data, 4)[0] + 8 != len(data):
        raise ValueError("Invalid CLST length")
    name = data[8:28].partition(b"\0")[0].decode("ascii")
    bounds = np.frombuffer(data, "<f4", 10, 32)
    if not name or not np.isfinite(bounds).all() or (bounds[4:7] > bounds[7:10]).any():
        raise ValueError("Invalid model name or bounds")
    ns, nb, nf, lines, flags, so, bo, line_offset, vo, fo, *reserved = struct.unpack_from(
        "<4H10I", data, 72
    )
    if lines or line_offset or any(reserved) or flags & ~10:
        raise ValueError(f"{name}: unsupported collision primitive or flags")

    def block(count, offset, stride, dims):
        if not count:
            return np.empty((0, dims))
        if offset < 116 or offset + 4 + stride * count > len(data):
            raise ValueError(f"{name}: invalid primitive span")
        return np.ndarray((count, dims), "<f4", data, offset + 4, (stride, 4)).astype(float)

    spheres = block(ns, so, 20, 4)
    boxes = block(nb, bo, 28, 6).reshape(-1, 2, 3)
    if (
        (ns and nb and so + ns * 20 > bo)
        or (boxes[:, 0] > boxes[:, 1]).any()
        or (spheres[:, 3] < 0).any()
    ):
        raise ValueError(f"{name}: invalid primitive bounds")
    triangles = np.empty((0, 3, 3))
    if nf:
        start = max(116, so + ns * 20 if ns else 0, bo + nb * 28 if nb else 0)
        if not start <= vo < fo or fo + 4 + 8 * nf > len(data):
            raise ValueError(f"{name}: invalid vertex or face span")
        end = fo + 4
        if flags & 8:
            groups = struct.unpack_from("<I", data, fo)[0]
            end -= 4 + 28 * groups
        indices = np.frombuffer(data, "<u2", nf * 4, fo + 4).reshape(-1, 4)[:, :3]
        count = int(indices.max()) + 1
        if vo + 4 + count * 6 > end:
            raise ValueError(f"{name}: vertex index exceeds packed array")
        vertices = np.frombuffer(data, "<i2", count * 3, vo + 4).reshape(-1, 3) / 128.0
        triangles = vertices[indices]
    for values in (boxes, spheres, triangles):
        if not np.isfinite(values).all() or (np.abs(values) > 4096).any():
            raise ValueError(f"{name}: invalid collision coordinate")
    return Collision(name, boxes, spheres, triangles)


def read_scene(
    archive: Path, selection: list[Placement], reference: Path | None = None
) -> tuple[list[tuple[Placement, Collision]], str]:
    """Read selected ZIP members in memory and optionally require byte parity.

    The fingerprint covers model content *and* the exact placements in this
    scene. Matching reference files confirm mesh reuse, not current placement.
    """
    if not selection or len(selection) > 1024 or len({p.area for p in selection}) != 1:
        raise ValueError("Expected a bounded selection within a single area")
    names = {p.model.casefold() for p in selection}
    found = {}
    scene = []
    digest = sha256()
    with ZipFile(archive) as src:
        for entry in src.infolist():
            member = PurePosixPath(entry.filename)
            key = member.stem.casefold()
            if key not in names or member.suffix.casefold() != ".cls":
                continue
            if key in found or entry.file_size > 4_000_000 or entry.flag_bits & 1:
                raise ValueError(f"{key}: ambiguous, oversized or encrypted geometry")
            found[key] = entry
        if names != found.keys():
            raise ValueError(f"Missing collisions: {sorted(names - found.keys())[:5]}")
        if sum(found[p.model.casefold()].file_size for p in selection) > 16_000_000:
            raise ValueError("Collision selection too large")
        cache = {}
        for placement in selection:
            placement.axes()
            key = placement.model.casefold()
            if key not in cache:
                entry = found[key]
                raw = src.read(entry)
                if reference is not None:
                    source = (reference / entry.filename).resolve()
                    if (
                        not source.is_relative_to(reference.resolve())
                        or source.stat().st_size != len(raw)
                        or source.read_bytes() != raw
                    ):
                        raise ValueError(f"{key}: reference collision differs")
                model = read_collision(raw)
                if model.name.casefold() != key:
                    raise ValueError(f"{key}: collision model name mismatch")
                cache[key] = model, sha256(raw).digest()
            model, checksum = cache[key]
            digest.update(checksum)
            digest.update(struct.pack("<i7d", placement.area, *placement.xyz, *placement.quat))
            scene.append((placement, model))
    return scene, digest.hexdigest()
