"""An optional contrast check for the tiny, fixed-position speed field.

Fit on reviewed native crops from other runs of the same HUD. No bundled data,
no network, no temporal smoothing. Unknown and stationary are distinct states.
The weak result is intended for measuring motion, never confirming a stop.
"""

from __future__ import annotations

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
        for group in groups:
            if len(group) < 2:
                raise ValueError("missing_reference")
            a = _feature(np.median(np.stack(group), axis=0))
            if a is None:
                raise ValueError("blank_reference")
            bank.append(a)
        self.bank = np.stack(bank)
        if (self.bank @ self.bank.T - np.eye(len(groups))).max() > 0.995:
            raise ValueError("duplicate_reference")
        self.bank.flags.writeable = False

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
