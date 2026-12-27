"""Passive angular stability of a native scooter HUD at independently observed rest.

Only differences are returned. This module has no steering, clearance or
absolute bearing API. All images and telemetry must be fresh and synchronous.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations

import cv2
import numpy as np


@dataclass(frozen=True, eq=False)
class ArrowSample:
    """One raw BGR radar tile and its matched observation, before any smoothing."""

    roi: np.ndarray
    ms: int
    yaw: float
    speed: int
    xy: tuple[float, float]
    meter: str
    source: str
    score: float
    fine: float
    power: int
    steer: int
    broad: bool = False
    glyphs: bool = False


@dataclass(frozen=True)
class ArrowStability:
    """Signed last minus first in degrees, plus bounds across all pairs."""

    glyph_delta_deg: float
    heading_delta_deg: float
    glyph_span_deg: float
    heading_span_deg: float
    max_mask_difference_px: float


@dataclass(frozen=True, eq=False)
class _Glyph:
    degrees: float
    weights: np.ndarray
    patch: np.ndarray


_Y, _X = np.ogrid[-116:118, -116:118]
_R2 = _X**2 + _Y**2
_RING = (_R2 > 25**2) & (_R2 < 90**2)
_Z = np.arange(42) - 20.5 - 1j * (np.arange(42)[:, None] - 20.5)


def _wrap(degrees: float) -> float:
    return float((degrees + 180) % 360 - 180)


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _stationary(s):
    return (
        isinstance(s, ArrowSample)
        and isinstance(s.roi, np.ndarray)
        and s.roi.shape == (234, 234, 3)
        and s.roi.dtype == np.uint8
        and type(s.ms) is int
        and s.ms >= 0
        and _number(s.yaw, -180, 180)
        and type(s.xy) is tuple
        and len(s.xy) == 2
        and all(_number(v, -10000, 10000) for v in s.xy)
        and type(s.source) is str
        and s.source == "fit"
        and type(s.meter) is str
        and s.meter == "ocr"
        and all(_number(v, 0, 0) for v in (s.speed, s.power, s.steer))
        and _number(s.score, 0.72, 1)
        and _number(s.fine, 0.68, 1)
        and s.broad is False
        and s.glyphs is False
    )


def _glyph(roi: np.ndarray) -> _Glyph | None:
    patch = roi[95:137, 95:137].astype(float)
    rb = patch[:, :, 2] - patch[:, :, 0]
    # Isolate the central component from nearby map icons. Its extreme
    # pixels and hull play no role in determining the direction.
    _, labels = cv2.connectedComponents(np.uint8(rb >= 80))
    centre = labels[20, 20]
    core = labels == centre
    if not centre or not 294 <= core.sum() <= 324:
        return None
    bright = core & (np.max(np.abs(patch - (96, 220, 255)), axis=2) <= 4)
    dark = core & (np.max(np.abs(patch - (77, 176, 211)), axis=2) <= 4)
    if not all(112 <= zone.sum() <= 149 for zone in (bright, dark)):
        return None
    # The two differently shaded halves resolve the 120-degree ambiguity
    # of a third moment, without a previous orientation or a contour tip.
    across = _Z[bright].mean() - _Z[dark].mean()
    if not 8.3 <= abs(across) <= 10.1:
        return None
    axis = math.degrees(np.angle(across)) + 90
    support = cv2.dilate(np.uint8(core), np.ones((3, 3), np.uint8))
    weights = np.clip((rb - 7) / 152, 0, 1) * support
    mass = weights.sum()
    if not 278 <= mass <= 294:
        return None
    centre_of_mass = np.sum(_Z * weights) / mass
    z = _Z - centre_of_mass
    radius = np.abs(z)
    moment = np.sum(z**3 * weights)
    shape = abs(moment) / np.sum(radius**3 * weights)
    rms = math.sqrt(np.sum(radius**2 * weights) / mass)
    phase = math.degrees(np.angle(moment)) / 3
    angle = _wrap(phase + 120 * round((axis - phase) / 120))
    if not (
        0.69 <= shape <= 0.75
        and 8.02 <= rms <= 8.36
        and 3.2 <= abs(centre_of_mass) <= 4.0
        and abs(_wrap(axis - angle)) <= 7
        and abs(_wrap(math.degrees(np.angle(-centre_of_mass)) - angle)) <= 12
    ):
        return None
    return _Glyph(angle, weights, patch)


def _map_layer(roi):
    b, g, r = cv2.split(roi.astype(np.float32))
    valid = (b - g > 4) & (b - g < 40) & (abs(r - g) < 12) & (g > 44) & (g < 184)
    return g, valid


def _map_agrees(first, second):
    # A straight ride can leave the arrow unchanged. Require independent
    # evidence of negligible translation and rotation in the map annulus.
    diff = cv2.absdiff(first[_RING], second[_RING])
    if np.count_nonzero(diff) < 32 or diff.mean() > 1.5:
        return False
    a, ma = _map_layer(first)
    b, mb = _map_layer(second)
    mask = _RING & (cv2.erode(np.uint8(ma & mb), np.ones((3, 3), np.uint8)) > 0)
    if np.count_nonzero(mask) < 9000:
        return False
    middle = (a + b) * 0.5
    gx = cv2.Sobel(middle, cv2.CV_32F, 1, 0, scale=0.125)
    gy = cv2.Sobel(middle, cv2.CV_32F, 0, 1, scale=0.125)
    tangent = (gy * _X - gx * _Y) / 60
    design = np.column_stack((gx[mask], gy[mask], tangent[mask]))
    change = (b - a)[mask]
    # A single robust least-squares step around zero. The third parameter
    # is tangential displacement at a 60 px radius. Refuse ambiguous fits.
    weight = np.sqrt(np.minimum(1, 3 / np.maximum(np.abs(change), 1)))
    design *= weight[:, None]
    normal = design.T @ design
    if np.linalg.eigvalsh(normal)[0] < 12000:
        return False
    dx, dy, arc = np.linalg.solve(normal, design.T @ (change * weight))
    return math.hypot(dx, dy) <= 0.08 and abs(arc) <= 0.06


def parked_pair(samples: tuple[ArrowSample, ...] | list[ArrowSample]) -> ArrowStability | None:
    """Confirm only near-zero angular change on two or three consecutive observations.

    None means insufficient evidence. No observation is dropped to rescue
    an inconsistent triplet. Speed, pose, pedal and steering are mandatory
    independent inputs. This cannot establish that the road is clear.
    """
    if (
        type(samples) not in (tuple, list)
        or len(samples) not in (2, 3)
        or not all(_stationary(s) for s in samples)
        or any(not 60 <= b.ms - a.ms <= 175 for a, b in zip(samples, samples[1:]))
    ):
        return None
    for a, b in combinations(samples, 2):
        if math.dist(a.xy, b.xy) > 0.10 or abs(_wrap(a.yaw - b.yaw)) > 0.15:
            return None
    glyphs = []
    for sample in samples:
        glyph = _glyph(sample.roi)
        if glyph is None:
            return None
        glyphs.append(glyph)
    glyph_span = heading_span = max_difference = 0.0
    for i, j in combinations(range(len(samples)), 2):
        a, b = glyphs[i], glyphs[j]
        change = _wrap(b.degrees - a.degrees)
        heading = _wrap(change + samples[j].yaw - samples[i].yaw)
        difference = float(np.abs(b.weights - a.weights).sum())
        support = np.maximum(a.weights, b.weights) > 0.1
        color_change = np.abs(b.patch - a.patch)[support].mean(axis=0)
        if (
            abs(change) > 0.15
            or abs(heading) > 0.25
            or difference > 1.8
            or color_change.max() > 0.75
            or not _map_agrees(samples[i].roi, samples[j].roi)
        ):
            return None
        glyph_span = max(glyph_span, abs(change))
        heading_span = max(heading_span, abs(heading))
        max_difference = max(max_difference, difference)
    delta = _wrap(glyphs[-1].degrees - glyphs[0].degrees)
    heading_delta = _wrap(delta + samples[-1].yaw - samples[0].yaw)
    return ArrowStability(delta, heading_delta, glyph_span, heading_span, max_difference)
