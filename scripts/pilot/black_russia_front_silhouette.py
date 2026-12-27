"""Passive evidence of a growing dark silhouette above the scooter rider.

Consume the native road_view BGR probe, with no image retention. This does
not identify a vehicle, measure distance, authorize controls or clear a
previous alert. A change to a detailed vehicle model can end the signal.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

from .black_russia_radar import wrap


@dataclass(frozen=True, slots=True)
class Silhouette:
    """Visible portion in native screen pixels. The lower edge is clipped at 448."""

    left: int
    top: int
    width: int

    @property
    def height(self):
        return 448 - self.top

    @property
    def centre(self):
        return self.left + self.width // 2


@dataclass(frozen=True, slots=True)
class FrontEvidence:
    kind: Literal["unknown", "candidate", "growing"]
    shape: Silhouette | None = None
    samples: int = 0
    span_ms: int = 0


def _component(gray, threshold):
    count, _, stats, _ = cv2.connectedComponentsWithStats((gray < threshold).astype(np.uint8))
    found = None
    for i in range(1, count):
        x, y, w, h, area = stats[i].tolist()
        # The crop is 120x80 at half scale. Exclude side cuts, the top edge,
        # narrow poles, disconnected signs and sparse tree branches.
        if (
            x <= 0
            or x + w >= 120
            or y <= 0
            or y + h != 80
            or not 10 <= w <= 52
            or h < 10
            or not 0.44 * h <= w <= 1.55 * h
            or area < 0.72 * w * h
            or abs(2 * x + w - 120) > 75
        ):
            continue
        if found is not None:
            return None
        found = Silhouette(840 + 2 * x, 288 + 2 * y, 2 * w)
    return found


def front_silhouette(view: np.ndarray) -> Silhouette | None:
    """One supported shape in the standard 544x320 probe, or no evidence."""
    if not isinstance(view, np.ndarray) or view.dtype != np.uint8 or view.shape != (320, 544, 3):
        return None
    # Native [840,1080) x [288,448) above the helmet. Compare the component
    # with a local sky band at three contrast levels to veto unstable edges.
    gray = cv2.cvtColor(view[8:88, 212:332], cv2.COLOR_BGR2GRAY)
    background = float(np.median(gray[24:51]))
    shape = _component(gray, background - 20)
    if shape is None:
        return None
    for offset in (16, 24):
        other = _component(gray, background - offset)
        if (
            other is None
            or abs(other.centre - shape.centre) > 4
            or abs(other.top - shape.top) > 4
            or abs(other.width - shape.width) > 6
        ):
            return None
    return shape


@dataclass(frozen=True, slots=True)
class _Sample:
    seq: int
    ms: int
    yaw: float
    heading: float
    shape: Silhouette


def _follows(a, b):
    p, q = a.shape, b.shape
    return (
        b.seq == a.seq + 1
        and 80 <= b.ms - a.ms <= 220
        and abs(wrap(b.yaw - a.yaw)) <= 1
        and abs(wrap(b.heading - a.heading)) <= 1
        and abs(q.centre - p.centre) <= min(14, min(p.width, q.width) // 2)
        and -4 <= q.width - p.width <= 10
        and -2 <= q.height - p.height <= 12
    )


def _growing(window):
    if len(window) != 7:
        return False
    a, b = window[0], window[-1]
    shapes = [s.shape for s in window]
    return (
        600 <= b.ms - a.ms <= 1100
        and all(abs(wrap(s.yaw - a.yaw)) <= 2 for s in window)
        and all(abs(wrap(s.heading - a.heading)) <= 2 for s in window)
        and b.shape.width >= a.shape.width + 2
        and b.shape.height >= a.shape.height + 8
        and sum(q.height > p.height for p, q in zip(shapes, shapes[1:])) >= 3
    )


class FrontSilhouette:
    """One instance per continuous trusted scooter camera session.

    Feed each consecutive road probe with its acquisition time in monotonic
    milliseconds. Set trusted only for the native view and verified local
    pose. A missing frame, uncertain view or turn breaks the observation.
    Even a growing silhouette merely calls for independent hazard review.
    """

    def __init__(self):
        self._window: deque[_Sample] = deque(maxlen=7)

    def observe(
        self, seq: int, ms: int, view: np.ndarray, *, yaw: float, heading: float, trusted: bool
    ) -> FrontEvidence:
        valid = (
            trusted is True
            and type(seq) is int
            and seq >= 0
            and type(ms) is int
            and ms >= 0
            and all(type(v) in (float, int) and -180 <= v <= 180 for v in (yaw, heading))
            and abs(wrap(yaw - heading)) <= 6
        )
        shape = front_silhouette(view) if valid else None
        if shape is None:
            self._window.clear()
            return FrontEvidence("unknown")
        sample = _Sample(seq, ms, yaw, heading, shape)
        if self._window and not _follows(self._window[-1], sample):
            self._window.clear()
        self._window.append(sample)
        kind = "growing" if _growing(self._window) else "candidate"
        return FrontEvidence(kind, shape, len(self._window), ms - self._window[0].ms)
