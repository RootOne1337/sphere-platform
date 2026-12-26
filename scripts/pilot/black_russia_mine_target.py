"""Passive ore and conveyor targeting on a native mine HUD.

A task change invalidates the previous target immediately. No interaction,
capture, steering, position lookup or reward inference is performed here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .black_russia_marker import MarkerReader


@dataclass(frozen=True)
class Target:
    kind: str
    x: int
    y: int
    metres: int | None
    score: float
    digit_score: float
    clipped: bool
    evidence: str


def _clipped(x: int, y: int) -> bool:
    return not (80 < x < 1840 and 110 < y < 968)


def check_pair(first: Target | None, second: Target | None) -> Target | None:
    """Require two separate stationary readings before reporting a direction."""
    if first is None or second is None or first is second:
        return None
    if (
        first.kind not in ("ore", "belt")
        or first.kind != second.kind
        or first.metres != second.metres
    ):
        return None
    for target in (first, second):
        if (
            target.evidence not in ("pin", "compressed_pin", "ore_label")
            or target.clipped
            or _clipped(target.x, target.y)
            or type(target.metres) is not int
            or not 1 <= target.metres <= 99
            or (target.evidence == "ore_label" and target.kind != "ore")
            or not (0.80 if target.evidence == "ore_label" else 0.90) <= target.score <= 1
            or not 0.94 <= target.digit_score <= 1
        ):
            return None
    if math.hypot(first.x - second.x, first.y - second.y) > 6:
        return None
    return second


# These masks distinguish active task, handoff and digging views. A red
# cylinder and the same yellow ore label can persist after the task changes.
_HUD = {
    "ore": ("1030-outfit-end", (1478, 308, 1739, 363)),
    "belt": ("1048-tap-end", (1478, 308, 1739, 363)),
    "digging": ("1040-spot-end", (849, 574, 1070, 608)),
    "active": ("1030-outfit-end", (80, 550, 144, 642)),
    "header": ("1030-outfit-end", (1478, 266, 1645, 297)),
}
_SHAPES = {"label": (63, 200), "pin": (68, 56), "fragment": (63, 52)}
_SHAPES.update({k: (v - y, u - x) for k, (_, (x, y, u, v)) in _HUD.items()})


def _native(frame):
    return (
        isinstance(frame, np.ndarray) and frame.shape == (1080, 1920, 3) and frame.dtype == np.uint8
    )


def _hud(frame, key):
    x, y, u, v = _HUD[key][1]
    gray = cv2.cvtColor(frame[y:v, x:u], cv2.COLOR_BGR2GRAY)
    return gray if key == "header" else np.uint8(gray > 160) * 255


def _yellow(image):
    return cv2.inRange(image, (0, 112, 112), (45, 187, 187))


def _red(image):
    # A wider range than the PNG-only reader accommodates 4:2:0 compression.
    return cv2.inRange(image, (27, 28, 185), (120, 118, 255))


def _rb(image):
    return cv2.subtract(image[:, :, 2], image[:, :, 0])


def _glow(frame, x, y):
    b, g, r = cv2.split(frame[max(270, y - 100) : y + 135, max(0, x - 110) : x + 111])
    return int(np.count_nonzero((r > 105) & (cv2.subtract(r, g) > 66) & (cv2.subtract(r, b) > 55)))


def _match(patch, ref):
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(patch, ref, cv2.TM_CCOEFF_NORMED))
    return score, x, y


class MineTargetReader:
    """Pair a small private mine profile with the existing distance reader."""

    def __init__(self, templates: dict[str, np.ndarray], marker: MarkerReader):
        if set(templates) != set(_SHAPES):
            raise ValueError("Incomplete mine target profile")
        self._templates = {}
        for name, shape in _SHAPES.items():
            ref = templates[name]
            if ref.shape != shape or ref.dtype != np.uint8 or ref.std() < 8:
                raise ValueError(f"Invalid mine target feature {name}")
            self._templates[name] = ref.copy()
        self._marker = marker

    @classmethod
    def calibrate(cls, folder: str | Path, marker: MarkerReader) -> MineTargetReader:
        def read(stem):
            f = cv2.imread(str(Path(folder) / (stem + ".png")))
            if not _native(f):
                raise ValueError(f"Expected a native frame for {stem}")
            return f

        frames = {stem: read(stem) for stem in {source for source, _ in _HUD.values()}}
        templates = {key: _hud(frames[stem], key) for key, (stem, _) in _HUD.items()}
        frame = read("1075-between-end")
        templates["label"] = _yellow(frame[479:542, 1024:1224])
        templates["fragment"] = _red(frame[479:542, 1098:1150])
        templates["pin"] = _rb(read("1137-view-end")[382:450, 1062:1118])
        return cls(templates, marker)

    @classmethod
    def load(cls, path: str | Path, marker: MarkerReader) -> MineTargetReader:
        with np.load(path, allow_pickle=False) as data:
            return cls(dict(data), marker)

    def save(self, path: str | Path):
        with Path(path).open("wb") as stream:
            np.savez_compressed(stream, **self._templates)

    def _phase(self, frame):
        scores = {k: _match(_hud(frame, k), self._templates[k])[0] for k in _HUD}
        if scores["header"] < 0.94:
            return None
        tasks = [k for k in ("ore", "belt") if scores[k] >= 0.94]
        if len(tasks) != 1:
            return None
        if scores["digging"] >= 0.94 and scores["active"] < 0.65 and tasks[0] == "ore":
            return "digging"
        if scores["active"] >= 0.94 and scores["digging"] < 0.65:
            return tasks[0]
        return None

    def _pins(self, frame, kind):
        mask = _red(frame[270:])
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            left, top, w, h = cv2.boundingRect(contour)
            if not (35 <= w <= 41 and 51 <= h <= 57 and 1130 <= cv2.contourArea(contour) <= 1450):
                continue
            x, y = left + w // 2, 270 + top + h // 2
            if not (32 <= x <= 1888 and 38 <= y <= 1042):
                continue
            patch = _rb(frame[y - 38 : y + 38, x - 32 : x + 32])
            score, u, v = _match(patch, self._templates["pin"])
            if score < 0.90:
                continue
            cx, cy = x + u - 4, y + v - 4
            metres, ds = self._marker.read_distance(frame, cx, cy)
            yield Target(kind, cx, cy, metres, score, ds, _clipped(cx, cy), "compressed_pin")

    def _labels(self, frame, digging):
        mask = _yellow(frame[270:])
        if cv2.countNonZero(mask) < 400:
            return
        joined = cv2.dilate(mask, np.ones((29, 21), np.uint8))
        contours, _ = cv2.findContours(joined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            if not (90 <= w <= 300 and 40 <= h <= 140):
                continue
            left, top = max(0, x - 14), max(0, y - 18)
            patch = mask[top : y + h + 18, left : x + w + 14]
            if patch.shape[0] < 63 or patch.shape[1] < 200:
                continue
            score, u, v = _match(patch, self._templates["label"])
            cx, cy = left + u + 100, 270 + top + v + 31
            if score < 0.80 or _glow(frame, cx, cy) < 3000:
                continue
            # The label alone can identify a zone, even when the pin has
            # already disappeared. No distance or bearing in this case.
            clipped = _clipped(cx, cy)
            patch = _red(frame[cy - 31 : cy + 32, cx - 26 : cx + 26])
            fragment = _match(patch, self._templates["fragment"])[0]
            if digging or fragment < 0.84:
                evidence = "digging" if digging else "ore_zone"
                yield Target("ore", cx, cy, None, score, 0.0, clipped, evidence)
            else:
                metres, ds = self._marker.read_distance(frame, cx, cy)
                yield Target("ore", cx, cy, metres, min(score, fragment), ds, clipped, "ore_label")

    def read(self, frame: np.ndarray, expected: str | None = None) -> Target | None:
        """Read a single native BGR frame. A miss or task conflict returns None."""
        if not _native(frame):
            return None
        phase = self._phase(frame)
        kind = "ore" if phase == "digging" else phase
        if kind is None or (expected is not None and expected != kind):
            return None
        if phase != "digging":
            pin = self._marker(frame)
            pins = list(self._pins(frame, kind))
            if len(pins) > 1:
                return None
            if pin is not None:
                if pins and math.hypot(pin.x - pins[0].x, pin.y - pins[0].y) > 4:
                    return None
                return Target(
                    kind, pin.x, pin.y, pin.metres, pin.score, pin.digit_score, pin.clipped, "pin"
                )
            if pins:
                return pins[0]
        if kind == "ore":
            labels = list(self._labels(frame, phase == "digging"))
            if len(labels) == 1:
                return labels[0]
        return None

    __call__ = read


@dataclass(frozen=True)
class BeltScene:
    """Static viewpoint match. No bearing, target, distance, task or receipt."""

    inliers: int
    matches: int
    hull_px2: int
    scale: float
    shift_px: tuple[float, float]


def check_scene_pair(first: BeltScene | None, second: BeltScene | None) -> BeltScene | None:
    """Two similar views of the calibrated scene, even after a task change."""
    if first is None or second is None or first is second:
        return None
    if (
        abs(first.scale - second.scale) <= 0.045
        and math.dist(first.shift_px, second.shift_px) <= 50
    ):
        return second
    return None


def _scene_features(frame):
    # Keep a band of the cavern. Exclude chat, HUD, avatar, the ore carried
    # at lower right and moving yellow / red overlays with a margin.
    crop = frame[270:660, 230:1420]
    mask = np.full(crop.shape[:2], 255, dtype=np.uint8)
    mask[:, :40] = 0
    mask[98:, 525:898] = 0
    mask[355:] = 0
    mask[310:, 780:] = 0
    b, g, r = cv2.split(crop)
    glow = np.uint8((r > 105) & (cv2.subtract(r, g) > 66) & (cv2.subtract(r, b) > 55)) * 255
    mask[cv2.dilate(_yellow(crop), np.ones((25, 27), np.uint8)) > 0] = 0
    mask[cv2.dilate(glow, np.ones((140, 100), np.uint8)) > 0] = 0
    orb = cv2.ORB_create(900, fastThreshold=8, edgeThreshold=19)
    points, features = orb.detectAndCompute(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), mask)
    return np.float32([q.pt for q in points]).reshape(-1, 2), features


def _mutual(a, b):
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)

    def unique(src, dst):
        return {
            x.queryIdx: x.trainIdx
            for x, y in matcher.knnMatch(src, dst, k=2)
            if x.distance < 0.8 * y.distance
        }

    forward = unique(a, b)
    reverse = unique(b, a)
    return [(i, j) for i, j in forward.items() if reverse.get(j) == i]


class BeltSceneReader:
    """Optional appearance-only check against one verified near-belt view."""

    def __init__(self, points: np.ndarray, features: np.ndarray):
        if (
            features is None
            or points.ndim != 2
            or not 22 <= len(points) <= 900
            or points.shape != (len(points), 2)
            or points.dtype != np.float32
            or not np.isfinite(points).all()
            or np.any(points < 0)
            or np.any(points >= (1190, 390))
            or features.shape != (len(points), 32)
            or features.dtype != np.uint8
        ):
            raise ValueError("Invalid belt scene calibration")
        self._points = points.copy()
        self._features = features.copy()

    @classmethod
    def calibrate(cls, frame: np.ndarray) -> BeltSceneReader:
        if not _native(frame):
            raise ValueError("Expected a native BGR frame")
        scene = cls(*_scene_features(frame))
        if scene.read(frame) is None:
            raise ValueError("Insufficient static coverage in reference")
        return scene

    @classmethod
    def load(cls, path: str | Path) -> BeltSceneReader:
        with np.load(path, allow_pickle=False) as data:
            if set(data.files) != {"points", "features"}:
                raise ValueError("Incomplete belt scene calibration")
            return cls(data["points"], data["features"])

    def save(self, path: str | Path):
        with Path(path).open("wb") as stream:
            np.savez_compressed(stream, points=self._points, features=self._features)

    def read(self, frame: np.ndarray) -> BeltScene | None:
        if not _native(frame):
            return None
        points, features = _scene_features(frame)
        if features is None or len(points) < 22:
            return None
        pairs = _mutual(self._features, features)
        if len(pairs) < 22:
            return None
        src = self._points[[i for i, _ in pairs]]
        dst = points[[j for _, j in pairs]]
        matrix, mask = cv2.estimateAffinePartial2D(
            src, dst, method=cv2.RANSAC, ransacReprojThreshold=5
        )
        if matrix is None:
            return None
        keep = src[mask.ravel() == 1]
        if len(keep) < 22 or len(keep) < 0.46 * len(pairs):
            return None
        # A local repeated lamp, inscription or one column is insufficient.
        area = int(cv2.contourArea(cv2.convexHull(keep)))
        w, h = np.ptp(keep, axis=0)
        scale = float(np.linalg.norm(matrix[0, :2]))
        angle = math.degrees(math.atan2(matrix[1, 0], matrix[0, 0]))
        if area < 35000 or w < 300 or h < 115 or not 0.88 <= scale <= 1.15 or abs(angle) > 6:
            return None
        centre = np.array([595, 195, 1])
        dx, dy = matrix @ centre - centre[:2]
        return BeltScene(len(keep), len(pairs), area, scale, (float(dx), float(dy)))

    __call__ = read
