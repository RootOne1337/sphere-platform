"""Short-horizon pose updates for the local foreground scooter experiment."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .black_russia_alignment import recover_alignment
from .black_russia_axis import AxisHold, corroborate, estimate
from .black_russia_evening import evening_pair
from .black_russia_facade import recover_facade
from .black_russia_field import Pose, night_signal, offset, register
from .black_russia_gauge import line
from .black_russia_localizer import ORIGIN, PXM, ref
from .black_russia_radar import Uncertain, mini_angle, tile, wrap


def bearing(p):
    return wrap(p.arrow + 90)


def direction(yaw):
    a = math.radians(yaw)
    return np.array([math.cos(a), math.sin(a)])


def acquire(session, frame):
    """Cold start from a complete new observation, with no route hint."""
    q = session.atlas.global_fix(frame, engine=session.engine)
    seed = np.asarray(q.xy) + offset(q.yaw)
    roi = tile(frame)
    try:
        p = register(roi, session.atlas.raster, seed, q.yaw, acquire=True)
    except Uncertain as exc:
        if str(exc) != "weak_acquisition" or q.score < 0.715 or q.margin < 0.09:
            raise
        p = register(roi, session.atlas.raster, seed, q.yaw)
    if math.dist(seed, p.xy) > 2.50 or abs(wrap(p.yaw - q.yaw)) > 3:
        raise Uncertain("global_local_disagreement")
    return p


def relocate(roi, raster, prior, dt, speed, rate):
    """Preserve the original failure if independent facade confirmation fails."""
    try:
        return _relocate(roi, raster, prior, dt, speed, rate)
    except Uncertain as exc:
        if str(exc) in ("weak_registration", "low_align"):
            try:
                return recover_facade(roi, raster, prior, dt=dt, speed=speed, rate=rate)
            except Uncertain:
                pass
        raise


def _relocate(roi, raster, prior, dt, speed, rate):
    projected = np.asarray(prior.xy) + direction(bearing(prior)) * min(4, dt * 0.35 * speed)
    yaw = float(prior.yaw + np.clip(rate * dt, -25, 25))
    try:
        q = register(roi, raster, projected, yaw)
        if q.detail > 0.65 and abs(wrap(q.yaw - yaw)) < 3.2 and math.dist(q.xy, projected) < 2.05:
            return q
    except Uncertain:
        pass
    x, y = projected - offset(prior.yaw)
    u, v = ORIGIN + x * PXM, ORIGIN - y * PXM
    proposals = [(0.0, yaw + d, u, v) for d in [0, -19.5, 19.5]]
    try:
        solutions = ref(roi, raster, proposals)
    except Uncertain as exc:
        if str(exc) not in ("too_little_map", "little_detail"):
            raise
        solutions = ref(roi, raster, proposals, signal=night_signal)
        if not len(solutions) or solutions[0][0] < 0.66:
            raise
    if not len(solutions) or solutions[0][0] < 0.495:
        raise Uncertain("low_align")
    q = register(roi, raster, projected, float(solutions[0, 1]))
    if math.dist(projected, q.xy) > 3.2 or abs(wrap(q.yaw - prior.yaw)) > 37:
        raise Uncertain("motion_rejected")
    return q


@dataclass(frozen=True)
class Guide:
    """Centre of a visually checked straight GPS segment, in driving order."""

    start: tuple[float, float]
    end: tuple[float, float]

    def project(self, prior, seed, gps):
        delta = np.subtract(self.end, self.start)
        length = float(np.linalg.norm(delta))
        if not (delta.shape == (2,) and 8 <= length <= 600):
            return None
        axis = delta / length
        yaw = math.degrees(math.atan2(axis[1], axis[0]))
        if abs(wrap(prior.yaw - yaw)) >= 12:
            return None
        if not 0 <= np.dot(axis, seed - self.start) <= length:
            return None
        adjusted = wrap(yaw + gps[0])
        if abs(wrap(adjusted - prior.yaw)) > 5:
            return None
        right = np.array([axis[1], -axis[0]])
        expected = np.dot(right, self.start - seed)
        correction = expected - gps[1]
        if abs(correction) > 2.65 or abs(expected) > 8:
            return None
        return seed + right * correction * 0.35, adjusted


class Tracker:
    def __init__(self, raster, pose, guides=(), *, axis_coast=False):
        if type(axis_coast) is not bool:
            raise Uncertain("invalid_axis_mode")
        self.axis_coast = axis_coast
        self.raster = raster
        self.pose = pose
        self.guides = tuple(guides)
        self.last_good = None
        self.last_roi = None
        self.rate = 0.0

    def bridge(self, roi, gps, ms, dt, v, avg):
        """A missing fit never permits acceleration. Allow only an unambiguous guide."""
        p = self.pose
        if (
            gps is None
            or self.last_good is None
            or not 0 < dt <= 0.25
            or not 0 < ms - self.last_good <= 850
            or v is None
            or v < 1
            or abs(wrap(p.yaw - bearing(p))) > 11
        ):
            return None
        seed = np.asarray(p.xy) + direction(bearing(p)) * dt * avg / 3.6
        options = [q for guide in self.guides if (q := guide.project(p, seed, gps)) is not None]
        if len(options) != 1:
            return None
        xy, yaw = options[0]
        return Pose(tuple(map(float, xy)), yaw, 0.0, 0.0, wrap(mini_angle(roi) + yaw - 180))

    def observe(self, roi, ms, v, previous):
        p = self.pose
        dt = (ms - previous["ms"]) * 0.001 if previous else 0
        if previous and not 0 < dt <= 0.375:
            raise Uncertain("stale_measurement")
        v0 = previous["v"] if previous else None
        avg = (
            0.5 * (v + v0)
            if v is not None and v0 is not None
            else (v if v is not None else (v0 or 0))
        )
        gps = line(roi)
        try:
            q = relocate(roi, self.raster, p, dt, avg, self.rate)
            source = "fit"
        except Uncertain as e:
            if str(e) not in ("weak_registration", "low_align", "unstable_fit"):
                raise
            q = self.bridge(roi, gps, ms, dt, v, avg)
            if q is None:
                raise
            source = "gps"
        if isinstance(p, AxisHold):
            if previous is None or source != "fit":
                raise Uncertain("axis_reacquisition")
            corroborate(p, q, seconds=dt, previous=previous, speed=v)
        result = self._accept(p, q, gps, source, ms, dt)
        self.last_roi = (
            roi.copy()
            if source == "fit"
            and isinstance(roi, np.ndarray)
            and roi.shape == (234, 234, 3)
            and roi.dtype == np.uint8
            else None
        )
        return result

    def verify_single(self, roi, ms, v, previous, reason):
        """One neutral update following a failed fit and unavailable GPS bridge."""
        if (
            previous is None
            or self.last_good is None
            or previous.get("ms") != self.last_good
            or previous.get("source") != "fit"
            or v is None
            or not 0 < ms - self.last_good <= 250
        ):
            raise Uncertain("alignment_history")
        if reason == "jump" and self.axis_coast:
            if previous.get("v") is None or previous.get("meter") != "ocr":
                raise Uncertain("axis_history")
            dt = (ms - self.last_good) * 0.001
            failed = relocate(roi, self.raster, self.pose, dt, (previous["v"] + v) * 0.5, self.rate)
            q = estimate(
                self.last_roi,
                roi,
                self.raster,
                self.pose,
                failed,
                seconds=dt,
                previous=previous,
                speed=v,
            )
            self.last_roi = None
            return self._accept(self.pose, q, None, "alignment", ms, dt)
        if reason == "little_detail":
            q = evening_pair(
                self.last_roi,
                roi,
                self.raster,
                self.pose,
                ms=ms,
                previous=previous,
                speed=v,
                rate=self.rate,
            )
            self.last_roi = None
            return self._accept(self.pose, q, None, "alignment", ms, (ms - self.last_good) * 0.001)
        q = recover_alignment(
            roi,
            self.raster,
            self.pose,
            reason=reason,
            ms=ms,
            previous=previous,
            speed=v,
            rate=self.rate,
        )
        return self._accept(self.pose, q, None, "alignment", ms, (ms - self.last_good) * 0.001)

    def _accept(self, p, q, gps, source, ms, dt):
        if math.dist(p.xy, q.xy) > 1.16 + dt * 17.0 or abs(wrap(q.arrow - p.arrow)) > 5 + dt * 135:
            raise Uncertain("jump")
        if dt:
            self.rate = 0.32 * self.rate + 0.68 * wrap(q.yaw - p.yaw) / dt
        if source == "fit":
            self.last_good = ms
        self.pose = q
        return q, gps, source
