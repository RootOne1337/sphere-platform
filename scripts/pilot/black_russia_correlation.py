"""Bounded reuse of the two source transforms for a single minimap candidate.

The target is OpenCV's valid TM_CCORR with a 135-square source and 117-square
template. Unusual shapes, untested backends and failed probes use the ordinary
implementation. Nothing about the map, the driver or the device is cached
across candidates.
"""

from __future__ import annotations

from functools import lru_cache

import cv2
import numpy as np


def score_map(source, squares, template, mask, minimum):
    cross = cv2.matchTemplate(source, template, cv2.TM_CCORR)
    mean = cv2.matchTemplate(source, mask, cv2.TM_CCORR)
    energy = cv2.matchTemplate(squares, mask, cv2.TM_CCORR)
    return _score(cross, mean, energy, mask, minimum)


def _score(cross, mean, energy, mask, minimum):
    count = mask.sum()
    return cross / np.sqrt(np.maximum(energy - mean * mean / count, count * minimum**2))


def _project(x):
    padded = cv2.copyMakeBorder(x.astype(np.float64), 0, 18, 0, 18, cv2.BORDER_CONSTANT, value=0)
    return cv2.dft(padded, nonzeroRows=117)


def _correlate(a, b):
    # Round each correlation before computing variance, as matchTemplate does.
    spectrum = cv2.mulSpectrums(a, b, 0, conjB=True)
    full = cv2.idft(spectrum, flags=cv2.DFT_SCALE | cv2.DFT_REAL_OUTPUT, nonzeroRows=19)
    return full[:19, :19].astype(np.float32)


@lru_cache(maxsize=1)
def _compatible():
    """Probe the host backend once. Only this boolean survives the call."""
    rng = np.random.default_rng(907)
    image = rng.integers(-65, 191, (135, 135)).astype(np.float32)
    weights = rng.random((117, 117), dtype=np.float32)
    valid = np.float32(weights > 0.3)
    try:
        for src, tpl in ((image, weights - 0.5), (image, valid), (image * image, valid)):
            actual = _correlate(cv2.dft(src.astype(np.float64)), _project(tpl))
            expected = cv2.matchTemplate(src, tpl, cv2.TM_CCORR)
            if actual.tobytes() != expected.tobytes():
                return False
    except (cv2.error, AttributeError, TypeError, ValueError):
        return False
    return True


def _plane(value, side):
    return value.shape == (side, side) and value.dtype == np.float32 and value.flags.c_contiguous


class ScoreWindow:
    """Immutable snapshot of one grid patch during a sweep over angles."""

    def __init__(self, source):
        self._source = source.copy(order="K")
        self._squares = self._source * self._source
        self._spectra = None
        if _plane(self._source, 135) and _compatible():
            try:
                self._spectra = (
                    cv2.dft(self._source.astype(np.float64)),
                    cv2.dft(self._squares.astype(np.float64)),
                )
            except cv2.error:
                self._spectra = None

    def score(self, template, mask, minimum):
        if self._spectra is not None and _plane(template, 117) and _plane(mask, 117):
            try:
                image, squares = self._spectra
                weight = _project(mask)
                return _score(
                    _correlate(image, _project(template)),
                    _correlate(image, weight),
                    _correlate(squares, weight),
                    mask,
                    minimum,
                )
            except cv2.error:
                self._spectra = None
        return score_map(self._source, self._squares, template, mask, minimum)
