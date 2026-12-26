"""An optional contrast check for the tiny, fixed-position speed field.

Fit on reviewed native crops from other runs of the same HUD. No bundled data,
no network, no temporal smoothing. Unknown and stationary are distinct states.
The weak result is intended for measuring motion, never confirming a stop.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np


def _check(a):
    return isinstance(a, np.ndarray) and a.shape == (40, 80) and a.dtype == np.uint8


def _feature(a):
    # Suppress the moving snow/ground texture behind the white numerals.
    smooth = cv2.GaussianBlur(np.float32(a), (3, 3), 0.75)
    edge = (smooth - cv2.GaussianBlur(smooth, (0, 0), 4.3))[5:37, 16:64]
    std = float(edge.std())
    if not np.isfinite(std) or std < 2.8:
        return None
    limited = np.clip(edge, -1.8 * std, 1.8 * std).ravel()
    return limited / np.linalg.norm(limited)


@dataclass(frozen=True)
class Evidence:
    value: int
    score: float
    margin: float


class Contrast:
    """Build 39 competing shapes locally. No missing or unlabeled classes."""

    def __init__(self, examples):
        groups = [[] for _ in range(39)]
        for idx, (value, patch) in enumerate(examples):
            if idx >= 4096:
                raise ValueError("calibration_quota")
            if type(value) is not int or not 0 <= value <= 38 or not _check(patch):
                raise ValueError("invalid_example")
            groups[value].append(patch.copy())
        bank = []
        masks = []
        for group in groups:
            if len(group) < 2:
                raise ValueError("missing_reference")
            prototype = np.median(np.stack(group), axis=0)
            masks.append(prototype.ravel())
            a = _feature(prototype)
            if a is None:
                raise ValueError("blank_reference")
            bank.append(a)
        self.bank = np.stack(bank)
        if (self.bank @ self.bank.T - np.eye(len(groups))).max() > 0.995:
            raise ValueError("duplicate_reference")
        self.bank.flags.writeable = False
        self.ink = []
        for threshold in (235, 234):
            mask = (np.stack(masks) >= threshold).astype(np.float32)
            counts = mask.sum(1)
            mask.flags.writeable = counts.flags.writeable = False
            self.ink.append((mask, counts))

    def native(self, gray):
        """Read the opaque strokes of this specific native winter HUD.

        Video and rescaled images are not calibration sources at run time.
        Two independent masks must agree with the high-pass digit shape.
        Reject partial tens, missing prototypes and unknown speeds.
        """
        if not _check(gray) or gray.max() != 253:
            return None
        a = _feature(gray)
        if a is None:
            return None
        shape = np.einsum("ij,j->i", self.bank, a, optimize=False)
        best = int(np.argmax(shape))
        if best > 36 or shape[best] < 0.69:
            return None
        for (reference, counts), cutoff, floor, margin in zip(
            self.ink, (252, 253), (0.848, 0.833), (0.032, 0.026), strict=True
        ):
            strokes = (gray.ravel() >= cutoff).astype(np.float32)
            size = int(strokes.sum())
            if not 96 <= size <= 1000:
                return None
            overlap = np.einsum("ij,j->i", reference, strokes, optimize=False)
            scores = overlap / (counts + size - overlap)
            first, second = np.argsort(scores)[-2:][::-1]
            if first != best or scores[first] < floor or scores[first] - scores[second] < margin:
                return None
        return best

    def observe(self, gray) -> Evidence | None:
        if not _check(gray):
            return None
        a = _feature(gray)
        if a is None:
            return None
        # A small deterministic vector reduction without a BLAS thread pool.
        scores = np.einsum("ij,j->i", self.bank, a, optimize=False)
        best, second = np.argsort(scores)[-2:][::-1]
        top = float(scores[best])
        gap = top - float(scores[second])
        if not (top > 0.746 and gap > 0.028 and 1 <= best <= 36):
            return None
        return Evidence(int(best), top, gap)


def assist(reader, gray, ms, rows):
    """Short coasting bridge only. Require a recent independent reading."""
    if reader is None or len(rows) < 3:
        return None
    # The camera may sample faster than the controller. Bound evidence by
    # actual age; do not throw away a recent reading after eight frames.
    near = None
    newer = ms
    for row in reversed(rows):
        if not row["ms"] < newer or ms - row["ms"] > 850:
            return None
        newer = row["ms"]
        if row["v"] is None:
            continue
        if near is None:
            near = row
        if row.get("meter", "ocr") == "ocr":
            break
    else:
        return None
    candidate = reader.observe(gray)
    if candidate is None or not (
        candidate.score >= 0.8 and candidate.margin >= 0.03 and 1 <= candidate.value <= 36
    ):
        return None
    # Reject discontinuities at the observed rate, including sudden drops.
    if near is None:
        return None
    if not 0 < ms - near["ms"] <= 380 or abs(candidate.value - near["v"]) > 3 + 0.042 * (
        ms - near["ms"]
    ):
        return None
    return candidate.value


def coast_speed(ms, pose, rows):
    """Estimate recent motion along the ground from three real radar matches.

    Returns a 2-frame average, not instantaneous wheel speed. The caller must
    never use this to authorize a pedal, start or parked state.
    """
    if not all(math.isfinite(x) for x in (pose.luma, pose.detail, *pose.xy)):
        return None

    if len(rows) < 3:
        return None
    # The estimate must stay near a direct visual reading. A fresh digit
    # pair can extend coasting, but radar cannot renew its own time budget.
    primary = next(
        (r for r in reversed(rows[-25:]) if r["v"] is not None and r.get("meter", "ocr") == "ocr"),
        None,
    )
    if primary is None or not 0 < ms - primary["ms"] <= 1600:
        return None
    if ms - primary["ms"] > 1200 and not any(
        r.get("meter") == "contrast" and r["v"] is not None and 0 < ms - r["ms"] <= 800
        for r in reversed(rows[-12:])
    ):
        return None
    a, b = rows[-2:]
    if a["source"] != "fit" or b["source"] != "fit":
        return None
    if not (
        min(a["score"], b["score"], pose.luma) >= 0.64
        and min(a["fine"], b["fine"], pose.detail) >= 0.66
    ):
        return None
    d1 = b["ms"] - a["ms"]
    d2 = ms - b["ms"]
    if not (65 <= d1 <= 220 and 65 <= d2 <= 220 and 175 <= d1 + d2 <= 420):
        return None
    x, y = pose.xy
    one = (b["x"] - a["x"], b["y"] - a["y"])
    two = (x - b["x"], y - b["y"])
    u = math.hypot(*one) * 3600 / d1
    v = math.hypot(*two) * 3600 / d2
    if not (1.5 <= min(u, v) <= max(u, v) < 45 and abs(u - v) < 12):
        return None
    ab = one[0] * two[0] + one[1] * two[1]
    if ab < 0.84 * math.hypot(*one) * math.hypot(*two):
        return None
    angle = math.degrees(math.atan2(y - a["y"], x - a["x"]))
    if not abs((angle - b["dir"] + 180) % 360 - 180) <= 22:
        return None
    average = 3600 * math.hypot(x - a["x"], y - a["y"]) / (d1 + d2)
    if 2.5 <= average <= 39:
        return round(average, 1)
    return None
