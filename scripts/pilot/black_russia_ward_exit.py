"""Passive exit sign and street-side evidence for the observed hospital portal."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .black_russia_health import arc_fraction
from .black_russia_interior_atlas import load_bundle

# Native pixels relative to the yellow title. All reference pixels stay local.
_BOXES = {
    "title": (-167, -15, 167, 12),
    "line1": (-131, 45, 132, 74),
    "line2": (-149, 75, 151, 104),
}


@dataclass(frozen=True)
class ExitCue:
    """Centre and dimensions of a rotating arrow. An arrow alone is only a hint."""

    x: int
    y: int
    width: int
    height: int
    title_score: float
    prompt_score: float
    aligned: bool

    @property
    def ready(self) -> bool:
        return self.aligned and 0.94 <= self.title_score <= 1 and 0.90 <= self.prompt_score <= 1


def check_pair(first: ExitCue | None, second: ExitCue | None) -> ExitCue | None:
    """Two fresh stationary observations. Rotation changes the projected width."""
    if (
        first is None
        or second is None
        or first is second
        or not first.ready
        or not second.ready
        or math.hypot(first.x - second.x, first.y - second.y) > 8
        or abs(first.height - second.height) > 8
    ):
        return None
    return second


def _native(frame):
    return (
        isinstance(frame, np.ndarray) and frame.shape == (1080, 1920, 3) and frame.dtype == np.uint8
    )


def _text(frame, name, x, y, margin=0):
    left, top, right, bottom = _BOXES[name]
    patch = frame[y + top - margin : y + bottom + margin, x + left - margin : x + right + margin]
    if name == "title":
        return cv2.inRange(patch, (0, 180, 180), (75, 255, 255))
    return cv2.inRange(patch, (180, 180, 180), (255, 255, 255))


def _arrows(frame):
    mask = cv2.inRange(frame[270:], (182, 119, 118), (198, 135, 134))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if not (110 <= h <= 280 and 22 <= w <= h and 0 < y < len(mask) - h):
            continue
        filled = cv2.countNonZero(mask[y : y + h, x : x + w])
        if filled >= 2400 and 0.35 <= filled / (w * h) <= 0.94:
            yield x + w // 2, 270 + y + h // 2, w, h


class ExitReader:
    def __init__(self, templates: dict[str, np.ndarray]):
        if set(templates) != set(_BOXES):
            raise ValueError("Incomplete exit profile")
        self._templates = {}
        for name, (x, y, u, v) in _BOXES.items():
            ref = templates[name]
            if ref.shape != (v - y, u - x) or ref.dtype != np.uint8 or ref.std() < 8:
                raise ValueError("Invalid exit template")
            self._templates[name] = ref.copy()

    @classmethod
    def calibrate(cls, frame: np.ndarray, title_center=(1091, 546)) -> ExitReader:
        """Calibrate on a labelled native frame such as 1178-exit-near-end."""
        x, y = title_center
        if not _native(frame) or not (
            isinstance(x, (int, np.integer))
            and isinstance(y, (int, np.integer))
            and 167 <= x <= 1753
            and 285 <= y <= 976
        ):
            raise ValueError("Invalid frame or title centre")
        reader = cls({name: _text(frame, name, int(x), int(y)) for name in _BOXES})
        cue = reader(frame)
        if cue is None or not cue.ready:
            raise ValueError("Expected one arrow and three aligned captions")
        return reader

    def save(self, path: str | Path):
        with Path(path).open("wb") as stream:
            np.savez_compressed(stream, **self._templates)

    @classmethod
    def load(cls, path: str | Path) -> ExitReader:
        with np.load(path, allow_pickle=False) as archive:
            return cls(dict(archive))

    def __call__(self, frame: np.ndarray) -> ExitCue | None:
        if not _native(frame):
            return None
        found = list(_arrows(frame))
        if len(found) != 1:
            return None
        x, y, w, h = found[0]
        anchor = y - h // 2 + round(0.30 * h)
        if not (183 <= x <= 1737 and 301 <= anchor <= 960):
            return ExitCue(x, y, w, h, 0.0, 0.0, False)
        scores, offsets = {}, []
        for name, ref in self._templates.items():
            area = _text(frame, name, x, anchor, 16)
            _, scores[name], _, offset = cv2.minMaxLoc(
                cv2.matchTemplate(area, ref, cv2.TM_CCOEFF_NORMED)
            )
            offsets.append(offset)
        aligned = bool(np.all(np.ptp(offsets, axis=0) <= 2))
        return ExitCue(x, y, w, h, scores["title"], min(scores["line1"], scores["line2"]), aligned)


@dataclass(frozen=True)
class StreetFix:
    foot: tuple[float, float, float]
    visual_error: float
    grid_error: float


def confirm_arzamas(
    first: ExitCue | None,
    second: ExitCue | None,
    outside: np.ndarray,
    *,
    visual_xy: tuple[float, float],
    avatar_xyz: tuple[float, float, float],
    atlas: str | Path,
) -> StreetFix | None:
    """Verify this specific exit using two independently supplied fresh fixes.

    The caller verifies capture order and freshness. A disappearing sign, a
    loading screen or a street screenshot alone cannot certify a transition.
    """
    if check_pair(first, second) is None or arc_fraction(outside) is None or any(_arrows(outside)):
        return None
    try:
        visual = np.asarray(visual_xy, float)
        xyz = np.asarray(avatar_xyz, float)
    except (TypeError, ValueError):
        return None
    if (
        visual.shape != (2,)
        or xyz.shape != (3,)
        or not np.isfinite(xyz).all()
        or not np.isfinite(visual).all()
    ):
        return None
    error = math.dist(visual, xyz[:2])
    if error > 0.5 or math.dist(xyz[:2], (-286.988464, 574.754394)) > 2.0:
        return None
    graph, meta = load_bundle(Path(atlas) / "arzamas")
    if meta["site"] != "arzamas" or meta["type"] != "partial_exterior":
        raise ValueError("Expected the Arzamas exterior graph")
    contact = xyz - (0, 0, 1.04)
    try:
        index = graph.nearest(contact, tolerance=0.25)
    except ValueError:
        return None
    foot = tuple(map(float, graph.xyz[index]))
    return StreetFix(foot, error, math.dist(foot, contact))
