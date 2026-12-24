"""Small offline reference bank for revisiting places, not a map pose estimator.

The only accepted result is a place label. A point of capture can easily be ten
metres away from the visitor. Do not copy reference coordinates into a route.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from zipfile import ZipFile

import cv2
import numpy as np


@dataclass(frozen=True)
class Ring:
    descriptors: np.ndarray
    # bearing in degrees, elevation in degrees, source frame index
    rays: np.ndarray

    def __post_init__(self):
        a, b = self.descriptors, self.rays
        if not (
            a.dtype == np.uint8
            and a.shape == (len(a), 32)
            and 0 < len(a) <= 18000
            and b.dtype == np.float32
            and b.shape == (len(a), 3)
            and np.isfinite(b).all()
            and (b[:, 0] >= 0).all()
            and (b[:, 0] < 360).all()
            and (np.abs(b[:, 1]) <= 90).all()
            and (b[:, 2] >= 0).all()
            and (b[:, 2] < 18).all()
            and (b[:, 2] == np.floor(b[:, 2])).all()
        ):
            raise ValueError("Invalid ring")

    def save(self, path: Path):
        # Compact descriptors only. No raw image, chat, identity, device, map or coordinates.
        with path.open("xb") as stream:
            np.savez(stream, orb=self.descriptors, rays=self.rays)

    @classmethod
    def load(cls, path: Path):
        with ZipFile(path) as z:
            if sorted(z.namelist()) != ["orb.npy", "rays.npy"] or any(
                i.file_size > 600_000 for i in z.infolist()
            ):
                raise ValueError("Unexpected ring archive")
        with np.load(path, allow_pickle=False) as data:
            return cls(data["orb"], data["rays"])


@dataclass(frozen=True)
class Support:
    pairs: int = 0
    inliers: int = 0
    frames: int = 0
    sectors: int = 0
    cells: int = 0

    @property
    def enough(self):
        return self.inliers >= 32 and self.frames >= 4 and self.sectors >= 3 and self.cells >= 10


@dataclass(frozen=True)
class Decision:
    place: str | None
    reason: str
    evidence: dict[str, Support]


def describe_frame(detector, gray, frame, angle, *, focal=610.5, pitch=-0.06):
    """Project full-HD ORB features onto a sphere. Yaw is in degrees, pitch in radians."""
    if gray.shape != (1080, 1920) or gray.dtype != np.uint8:
        raise ValueError("Expected 1920 x 1080 luminance")
    if not (559 <= focal <= 677 and abs(pitch) < 0.65 and np.isfinite(angle)):
        raise ValueError("Uncalibrated lens")
    keys, desc = detector.detectAndCompute(gray, None)
    if not keys:
        return None
    xy = np.array([p.pt for p in keys])
    keep = (xy[:, 0] > 96) & (xy[:, 0] < 1824) & (xy[:, 1] > 92) & (xy[:, 1] < 927)
    if not keep.any():
        return None
    # Centre used by the build 1641 lens calibration, transformed from 640 x 360.
    x, y = (xy[keep, 0] - 959.8) / focal, (xy[keep, 1] - 512.5) / focal
    c, s = np.cos(pitch), np.sin(pitch)
    flat = c + y * s
    bearing = (angle - np.degrees(np.arctan2(x, flat))) % 360
    el = np.degrees(np.arctan2(s - y * c, np.hypot(flat, x)))
    rays = np.column_stack((bearing, el, np.full(len(x), frame))).astype(np.float32)
    rays[:, 0] %= 360
    return desc[keep], rays


def _spread(rays):
    frames = len(np.unique(rays[:, 2]))
    sectors = len(np.unique(rays[:, 0] // 45))
    cells = len(np.unique((rays[:, 0] // 4) * 100 + rays[:, 1] // 4))
    return frames, sectors, cells


def compare(query: Ring, reference: Ring) -> Support:
    """One vote per reference keypoint, followed by circular yaw/elevation consensus."""
    a, b = query.descriptors, reference.descriptors
    if min(len(a), len(b)) < 32:
        return Support()
    matches = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(a, b, k=2)
    pairs = sorted(
        (m.distance, m.queryIdx, m.trainIdx)
        for m, z in matches
        if m.distance < 0.77 * z.distance and m.distance < 59
    )
    unique = {}
    for _, q, r in pairs:
        unique.setdefault(r, q)
    if len(unique) < 2:
        return Support(len(unique))
    u = query.rays[list(unique.values())]
    v = reference.rays[list(unique)]
    delta = (u[:, 0] - v[:, 0]) % 360
    votes = np.bincount(delta.astype(np.int32) % 360, minlength=360)
    yaw = np.argmax(votes + np.roll(votes, -1) + np.roll(votes, 1)) + 0.5
    ok = (np.abs((delta - yaw + 180) % 360 - 180) < 2) & (np.abs(u[:, 1] - v[:, 1]) < 2.8)
    counts = tuple(map(min, _spread(u[ok]), _spread(v[ok])))
    return Support(len(unique), int(ok.sum()), *counts)


def choose(scores: Mapping[str, Support]) -> Decision:
    # A second strong location is a reason to abstain even if one of its
    # angular spread checks narrowly failed.
    ranked = sorted(scores.items(), key=lambda x: -x[1].inliers)
    if not ranked or not ranked[0][1].enough:
        return Decision(None, "insufficient_support", dict(scores))
    name, top = ranked[0]
    if len(ranked) > 1 and top.inliers < 2 * ranked[1][1].inliers:
        return Decision(None, "ambiguous_place", dict(scores))
    return Decision(name, "place_only", dict(scores))


def identify(query: Ring, references: Mapping[str, Ring]) -> Decision:
    return choose({name: compare(query, ring) for name, ring in references.items()})
