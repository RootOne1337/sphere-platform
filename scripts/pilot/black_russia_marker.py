"""Read the indoor target and metres from one local native BGR frame.

Use MarkerReader.calibrate with private, labelled examples, then save locally.
check_pair is a consistency check for two stationary observations. It has no
timing, scene, navigation or input privileges.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from math import hypot
from pathlib import Path

import cv2
import numpy as np

_PIN_MIN = 0.90
_GLYPH_MIN = 0.94
_GAP_MIN = 0.08
_UNIT = 10
_SHAPE = (1080, 1920, 3)


@dataclass(frozen=True)
class Marker:
    """Centre of the pin artwork in pixels. A clamped HUD pin carries no bearing."""

    x: int
    y: int
    score: float
    metres: int | None
    clipped: bool
    digit_score: float


def _native(frame: np.ndarray) -> bool:
    return isinstance(frame, np.ndarray) and frame.shape == _SHAPE and frame.dtype == np.uint8


def _clipped(x: int, y: int) -> bool:
    # Horizontal anchors at 67/1853 and bottom anchor at 979 on this HUD.
    return not (80 < x < 1840 and 110 < y < 968)


def check_pair(first: Marker | None, second: Marker | None) -> Marker | None:
    """Return the later sample if two stationary readings agree, else abstain.

    The caller supplies two fresh samples from the same scene and target.
    """
    if first is None or second is None or first is second:
        return None
    for obs in (first, second):
        if (
            obs.clipped
            or _clipped(obs.x, obs.y)
            or not _PIN_MIN <= obs.score <= 1
            or not _GLYPH_MIN <= obs.digit_score <= 1
            or type(obs.metres) is not int
            or not 1 <= obs.metres <= 99
        ):
            return None
    if first.metres != second.metres or hypot(first.x - second.x, first.y - second.y) > 5:
        return None
    return second


def _red(frame: np.ndarray) -> np.ndarray:
    return cv2.subtract(frame[:, :, 2], frame[:, :, 0])


def _candidates(frame: np.ndarray):
    # Exclude tiny HUD decorations before comparing the 56 x 68 pin.
    mask = cv2.inRange(frame, (40, 40, 204), (95, 95, 255))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if not (35 <= w <= 41 and 51 <= h <= 57 and 1140 <= cv2.contourArea(contour) <= 1450):
            continue
        if not 920 <= cv2.countNonZero(mask[y : y + h, x : x + w]) <= 1140:
            continue
        yield x + w // 2, y + h // 2


def _letters(frame: np.ndarray, x: int, y: int) -> list[np.ndarray]:
    """Segment one or two digits plus the unit. Require matching horizontal layout."""
    if not (36 <= x <= 1885 and 0 <= y <= 1015):
        return []
    crop = frame[y + 37 : y + 65, x - 36 : x + 35]
    mask = cv2.inRange(crop, (176, 176, 176), (255, 255, 255))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    letters = []
    for i, (left, top, w, h, _) in enumerate(stats[1:].tolist(), start=1):
        if not (8 <= w <= 21 and 19 <= h <= 22 and 2 <= top <= 5):
            continue
        glyph = np.zeros((22, 22), np.uint8)
        glyph[:h, :w] = labels[top : top + h, left : left + w] == i
        letters.append((left - 36 + w / 2, glyph))
    centres = {2: (-17.5, 12.5), 3: (-26.5, -9.5, 20.0)}.get(len(letters))
    if centres is None:
        return []
    letters.sort(key=lambda t: t[0])
    if any(abs(cx - target) > 2.5 for (cx, _), target in zip(letters, centres, strict=True)):
        return []
    return [glyph for _, glyph in letters]


class MarkerReader:
    """Fixed-scale, private pin and digit templates for the native HUD."""

    def __init__(self, pin: np.ndarray, labels: np.ndarray, glyphs: np.ndarray):
        if (
            pin.shape != (68, 56)
            or pin.dtype != np.uint8
            or np.ptp(pin) < 100
            or labels.ndim != 1
            or labels.dtype != np.uint8
            or not 11 <= labels.size <= 256
            or set(labels.tolist()) != set(range(_UNIT + 1))
            or glyphs.shape != (labels.size, 22, 22)
            or glyphs.dtype != np.uint8
            or glyphs.max() > 1
            or glyphs.sum(axis=(1, 2)).min() < 50
        ):
            raise ValueError("Invalid pin or glyph calibration")
        self._pin = pin.copy()
        self._labels = labels.copy()
        self._glyphs = glyphs.copy()
        self._sizes = self._glyphs.sum(axis=(1, 2))
        if any(
            self._classify(glyph)[0] != label for glyph, label in zip(glyphs, labels, strict=True)
        ):
            raise ValueError("Conflicting glyph calibration")

    @classmethod
    def load(cls, path: str | Path) -> MarkerReader:
        with np.load(path, allow_pickle=False) as data:
            if set(data.files) != {"pin", "labels", "glyphs"}:
                raise ValueError("Unexpected marker calibration fields")
            return cls(data["pin"], data["labels"], data["glyphs"])

    def save(self, path: str | Path) -> None:
        with Path(path).open("wb") as stream:
            np.savez_compressed(stream, pin=self._pin, labels=self._labels, glyphs=self._glyphs)

    @classmethod
    def calibrate(cls, examples: Iterable[tuple[np.ndarray, int, int, int]]) -> MarkerReader:
        """Learn from (native BGR frame, pin x, pin y, metres) examples.

        The first example must have an unobstructed pin. The remaining examples
        contribute only manually verified labels. Include all digits and both layouts.
        """
        pin = None
        labels = []
        glyphs = []
        for frame, x, y, metres in examples:
            if not _native(frame) or type(metres) is not int or not 1 <= metres <= 99:
                raise ValueError("Expected 1080p BGR and an integer from 1 to 99")
            if not (isinstance(x, int) and isinstance(y, int) and 34 <= y <= 1015):
                raise ValueError("Invalid pin coordinates")
            letters = _letters(frame, x, y)
            digits = [int(c) for c in str(metres)]
            if len(letters) != len(digits) + 1:
                raise ValueError("Missing or misaligned label")
            if pin is None:
                if not any(hypot(cx - x, cy - y) <= 3 for cx, cy in _candidates(frame)):
                    raise ValueError("First example requires a complete pin")
                pin = _red(frame[y - 34 : y + 34, x - 28 : x + 28])
            labels.extend([*digits, _UNIT])
            glyphs.extend(letters)
        if pin is None:
            raise ValueError("Empty marker calibration")
        return cls(pin, np.asarray(labels, np.uint8), np.stack(glyphs))

    def _classify(self, glyph: np.ndarray) -> tuple[int | None, float]:
        # Sørensen-Dice foreground agreement. Compare distinct labels, allowing
        # several examples of the same symbol at different subpixel offsets.
        # Fractional text positions can widen a glyph by one pixel. Keep
        # the full ink count in the denominator to penalise missing edges.
        overlap = np.maximum.reduce(
            [
                (self._glyphs * glyph).sum(axis=(1, 2)),
                (self._glyphs[:, :, 1:] * glyph[:, :-1]).sum(axis=(1, 2)),
                (self._glyphs[:, :, :-1] * glyph[:, 1:]).sum(axis=(1, 2)),
            ]
        )
        scores = np.zeros(_UNIT + 1)
        np.maximum.at(scores, self._labels, 2.0 * overlap / (self._sizes + glyph.sum()))
        best = int(scores.argmax())
        score = float(scores[best])
        scores[best] = 0
        if score < _GLYPH_MIN or score - scores.max() < _GAP_MIN:
            return None, 0.0
        return best, score

    def _read(self, frame: np.ndarray, x: int, y: int) -> tuple[int | None, float]:
        symbols = [self._classify(glyph) for glyph in _letters(frame, x, y)]
        if not symbols or symbols[-1][0] != _UNIT or symbols[0][0] == 0:
            return None, 0.0
        value = 0
        for digit, _ in symbols[:-1]:
            if digit is None or digit == _UNIT:
                return None, 0.0
            value = value * 10 + digit
        return value, min(score for _, score in symbols)

    def read_distance(self, frame: np.ndarray, x: int, y: int) -> tuple[int | None, float]:
        """Read only metres below a supplied pin centre, without validating the pin.

        Coordinates must come from separate evidence in this frame. Even a strong
        digit match gives no confidence in the centre or bearing.
        """
        if not _native(frame) or not all(
            type(value) is int or isinstance(value, np.integer) for value in (x, y)
        ):
            return None, 0.0
        x, y = int(x), int(y)
        if not (36 <= x <= 1885 and 34 <= y <= 1015):
            return None, 0.0
        return self._read(frame, x, y)

    def __call__(self, frame: np.ndarray) -> Marker | None:
        """Return at most one marker. A pin without readable metres is diagnostic only."""
        if not _native(frame):
            return None
        found = None
        for cx, cy in _candidates(frame):
            if not (31 <= cx <= 1889 and 37 <= cy <= 1043):
                continue
            crop = _red(frame[cy - 37 : cy + 37, cx - 31 : cx + 31])
            response = cv2.matchTemplate(crop, self._pin, cv2.TM_CCOEFF_NORMED)
            _, score, _, (dx, dy) = cv2.minMaxLoc(response)
            if not _PIN_MIN <= score <= 1:
                continue
            if found is not None:
                return None
            x, y = cx + dx - 3, cy + dy - 3
            metres, digit_score = self._read(frame, x, y)
            found = Marker(x, y, score, metres, _clipped(x, y), digit_score)
        return found
