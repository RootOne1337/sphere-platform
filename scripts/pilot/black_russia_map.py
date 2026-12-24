"""Estimate a position from the actual full-screen map and the matching client legend.

No route or spawn prior. No entry from a tutorial slide or DOM. Screen coordinates
originate at top left. The in-game full map faces north and has a uniform scale.
An estimate is not the authoritative player position. No device I/O in this module.
"""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from .black_russia_ui_state import frame, region_score

# Legend ID, centre and half-width of icon samples. These are calibration pixels,
# not world coordinates or places to tap. All occurrences are sought on each image.
ICONS = (
    (35, 543, 475, 15),  # Причал
    (37, 644, 665, 14),  # Банк
    (43, 517, 634, 15),  # Автошкола
    (47, 692, 665, 14),  # Мастерская
    (73, 683, 638, 15),  # Центр предпринимательства
    (77, 623, 706, 14),  # Рыболовный магазин
    (84, 722, 786, 14),  # Закусочная
    (78, 653, 827, 12),  # Магазин 24/7
    (83, 955, 219, 14),  # Ларёк
    (70, 735, 865, 14),  # Управление транспортом
    (46, 678, 829, 13),  # Пункт выдачи
)

MAP_HEADER = ((94, 51, 367, 97), (1787, 51, 1826, 96))
PIN_CARD = (1402, 812, 1600, 853)
TRACK_ON = (1350, 963, 1774, 1018)
TRACK_OFF = (1427, 960, 1672, 1012)


def coordinates(archive: Path) -> dict[int, list[tuple[float, float]]]:
    """Read only the public map legend. Never unpack arbitrary paths or private files."""
    with ZipFile(archive) as src:
        entry = src.getinfo("map-legend.json")
        if entry.file_size > 4_000_000:
            raise ValueError("Unexpected map legend size")
        raw = json.loads(src.read(entry))
    expected = {key for key, *_ in ICONS}
    table = {key: [] for key in expected}
    for obj in raw["objects"]:
        key = obj["legendId"]
        if key in expected:
            x, y = map(float, obj["coords"][:2])
            if not (abs(x) < 4000 and abs(y) < 4000):
                raise ValueError("Out-of-range landmark")
            table[key].append((x, y))
    if any(not v or len(v) > 160 for v in table.values()):
        raise ValueError("Unrecognised legend categories")
    return table


def arrow_pivot(arrow: np.ndarray) -> np.ndarray | None:
    """Return the centre of rotation in local pixels for the build 1641 player arrow.

    Its mass centre lies behind the pivot. A rotating axis-aligned bounding
    box wanders several pixels even when the character is completely still.
    The deepest concavity points towards the rear, between the two wings.
    """
    hull = cv2.convexHull(arrow, returnPoints=False)
    try:
        defects = cv2.convexityDefects(arrow, hull)
    except cv2.error:
        return None
    if defects is None:
        return None
    start, end, notch, depth = max(defects[:, 0], key=lambda item: item[3])
    wings = arrow[[start, end], 0].astype(float)
    width = np.linalg.norm(wings[0] - wings[1])
    if not (4.0 <= depth / 256 <= 11.0 and 24.0 <= width <= 43.0):
        return None
    border = arrow[hull[:, 0], 0].astype(float)
    tip = border[np.linalg.norm(border - arrow[notch, 0], axis=1).argmax()]
    axis = tip - wings.mean(0)
    length = np.linalg.norm(axis)
    if not 33.0 <= length <= 43.0:
        return None
    moments = cv2.moments(arrow)
    if moments["m00"] < 1:
        return None
    center = np.array([moments["m10"], moments["m01"]]) / moments["m00"]
    # Pixel centres rather than corner coordinates. Calibrated on stationary
    # rotations of this fixed-size glyph at the native 1920 x 1080 resolution.
    return center + 0.5 + 4.2 * axis / length


def color_marker(image: np.ndarray, *, red=False) -> tuple[float, float] | None:
    h, s, v = cv2.split(cv2.cvtColor(image, cv2.COLOR_BGR2HSV))
    hue = (h <= 5) | (h >= 174) if red else (h > 14) & (h < 34)
    mask = np.uint8(hue & (s > 110) & (v > 156))
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    hits = []
    for x, y, w, height, area in stats[1:]:
        if not (40 < x < 1870 and 64 < y < 1020):
            continue
        if red:
            if not (22 <= w <= 35 and 33 <= height <= 48 and 380 < area < 940):
                continue
        elif not (30 <= w <= 47 and 29 <= height <= 47 and 520 <= area <= 940):
            continue
        if not red:
            # Square badges and round POIs are not the notched arrow.
            roi = mask[y : y + height, x : x + w]
            contours, _ = cv2.findContours(roi, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            arrow = max(contours, key=cv2.contourArea)
            hull = cv2.convexHull(arrow)
            if len(cv2.approxPolyDP(hull, 4, True)) != 3:
                continue
            if not 0.65 < cv2.contourArea(arrow) / max(cv2.contourArea(hull), 1) < 0.94:
                continue
            pivot = arrow_pivot(arrow)
            if pivot is None:
                continue
            hits.append((float(x + pivot[0]), float(y + pivot[1])))
        else:
            hits.append((float(x + w * 0.5), float(y + height * 0.5)))
    return hits[0] if len(hits) == 1 else None


def fit_map(detections, legend):
    """Vote using pairs of different types. Require five types and independent baselines."""
    # The second axis is reflected exactly once here, including in the refit.
    hypotheses = []
    for kind, u, v in detections:
        if not (0 <= u < 1920 and 0 <= v < 1080):
            return None
        for x, y in legend.get(kind, ()):
            hypotheses.append((kind, u, v, x, -y))
    if len({r[0] for r in hypotheses}) < 5 or len(hypotheses) > 2300:
        return None
    h = np.asarray(hypotheses, dtype=np.float64)
    kinds, us, vs, xs, ys = h.T
    candidates = {}
    # Use well-separated detections with fewer possible correspondences for the seed.
    seeds = [i for i in range(len(h)) if len(legend[int(kinds[i])]) <= 10]
    if len(seeds) > 190 or len(seeds) < 2:
        return None
    for i, j in itertools.combinations(seeds, 2):
        if kinds[i] == kinds[j]:
            continue
        du, dv = us[i] - us[j], vs[i] - vs[j]
        dx, dy = xs[i] - xs[j], ys[i] - ys[j]
        if du * du + dv * dv < 100**2 or dx * dx + dy * dy < 50**2:
            continue
        scale = (dx * du + dy * dv) / (dx * dx + dy * dy)
        if not 0.12 < scale < 6.0 or math.hypot(scale * dx - du, scale * dy - dv) > 4:
            continue
        ox = us[i] - xs[i] * scale
        oy = vs[i] - ys[i] * scale
        d = np.hypot(xs * scale + ox - us, ys * scale + oy - vs)
        # A noisy short baseline can put distant inliers outside the final
        # radius. Refit a provisional model to distinct, well-dispersed types.
        # All final correspondences must still pass the original 4.9 px gate.
        if np.count_nonzero(d < 13) >= 5 and len(set(kinds[d < 4.9])) < 5:
            provisional = {}
            near = np.flatnonzero(d < 13)
            for m in near[np.argsort(d[near])]:
                provisional.setdefault(int(kinds[m]), int(m))
            if len(provisional) >= 5:
                rows = h[list(provisional.values())]
                xy, uv = rows[:, 3:5], rows[:, 1:3]
                p, q = xy.mean(0), uv.mean(0)
                den = np.sum((xy - p) ** 2)
                if den > 1:
                    sn = float(np.sum((xy - p) * (uv - q)) / den)
                    on = q - sn * p
                    residual = np.hypot(xs * sn + on[0] - us, ys * sn + on[1] - vs)
                    if max(residual[i], residual[j]) < 4.5:
                        d = residual
        idx = np.nonzero(d < 4.9)[0]
        if len(idx) < 5:
            continue
        best = {}
        for m in idx[np.argsort(d[idx])]:
            best.setdefault(int(kinds[m]), int(m))
        if len(best) >= 5:
            candidates[tuple(sorted(best.values()))] = True
    models = []
    for ids in candidates:
        rows = h[list(ids)]
        xy, uv = rows[:, 3:5], rows[:, 1:3]
        p, q = xy.mean(0), uv.mean(0)
        denom = np.sum((xy - p) ** 2)
        if denom < 1:
            continue
        scale = float(np.sum((xy - p) * (uv - q)) / denom)
        offset = q - scale * p
        residual = np.linalg.norm(xy * scale + offset - uv, axis=1)
        if np.ptp(uv[:, 0]) < 88 or np.ptp(uv[:, 1]) < 100:
            continue
        if np.linalg.svd(uv - q, compute_uv=False)[1] < 48:
            continue
        if not 0.12 < scale < 6.0 or residual.max() > 4.5 or np.median(residual) > 2.2:
            continue
        models.append((len(ids), float(np.median(residual)), scale, offset, rows))
    if not models:
        return None
    models.sort(key=lambda m: (-m[0], m[1]))
    best = models[0]
    for other in models[1:]:
        if other[0] < best[0] - 1:
            break
        # Compare predictions at screen centre, not just affine offsets.
        center = np.array([960.0, 540.0])
        mismatch = np.linalg.norm((center - best[3]) / best[2] - (center - other[3]) / other[2])
        if abs(other[2] / best[2] - 1) > 0.04 or mismatch * best[2] > 15:
            return None
    return best


class FullMap:
    def __init__(self, path: Path, archive: Path):
        self.legend = coordinates(archive)
        self.base = frame(path / "21-map-site.png")
        self.vignette = frame(path / "20-map.png")
        self.off = frame(path / "22-point.png")
        self.on = frame(path / "23-route.png")

    def state(self, gray):
        if (
            region_score(self.vignette, gray, (814, 181, 1105, 224)) > 0.90
            and region_score(self.vignette, gray, (1732, 159, 1785, 223)) > 0.90
        ):
            return "map_guide"
        if min(region_score(self.base, gray, r) for r in MAP_HEADER) < 0.80:
            return "unknown"
        if region_score(self.base, gray, (95, 51, 141, 96)) < 0.80:
            return "map_legend_or_obstructed"
        if region_score(self.on, gray, PIN_CARD) > 0.88:
            if region_score(self.on, gray, TRACK_ON) > 0.91:
                return "map_tracking"
            if region_score(self.off, gray, TRACK_OFF) > 0.91:
                return "map_pending"
            return "map_unresolved"
        return "map_open"

    def detect(self, gray):
        rows = []
        for kind, x, y, d in ICONS:
            motif = self.base[y - d : y + d, x - d : x + d]
            if motif.std() < 23:
                raise ValueError("Invalid landmark calibration")
            hits = cv2.matchTemplate(gray, motif, cv2.TM_CCOEFF_NORMED)
            yy, xx = np.nonzero(
                (hits > 0.80) & (hits == cv2.dilate(hits, np.ones((13, 13), np.uint8)))
            )
            if len(xx) > 60:
                continue
            rows.extend((kind, int(u + d), int(v + d)) for u, v in zip(xx, yy, strict=True))
        return rows

    def estimate(self, image):
        if image.shape != (1080, 1920, 3):
            raise ValueError("Full map needs the calibrated 1920x1080 native screen")
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        state = self.state(gray)
        result = {"screen": state, "valid": False}
        if state not in {"map_tracking", "map_pending", "map_open"}:
            return result
        player = color_marker(image)
        if player is None:
            return result
        model = fit_map(self.detect(gray), self.legend)
        if model is None:
            return result
        count, err, scale, offset, points = model

        def world(uv):
            x, y = (np.array(uv) - offset) / scale
            return [round(float(x), 1), round(float(-y), 1)]

        result.update(
            valid=True,
            player_px=player,
            xy=world(player),
            types=count,
            landmark_ids=sorted(int(i) for i in points[:, 0]),
            median_error_px=round(err, 2),
            px_per_m=round(scale, 6),
        )
        if state in {"map_tracking", "map_pending"}:
            marker = color_marker(image, red=True)
            if marker:
                result.update(
                    marker_px=marker,
                    marker_xy=world(marker),
                    distance_m=round(math.dist(player, marker) / scale, 1),
                )
        return result
