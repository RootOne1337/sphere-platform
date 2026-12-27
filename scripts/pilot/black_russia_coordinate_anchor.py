"""Passive, single-stop verification of an already observed scooter checkpoint.

No command, device, route search or release API. The caller owns the session,
the one-attempt latch and the actual time stamps. This result is evidence for
one stationary observation only. Do not pass it off as an ordinary global fix.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import islice
from numbers import Real

import cv2
import numpy as np

from . import black_russia_coordinates as coordinates
from .black_russia_field import offset
from .black_russia_field import register as local_fit
from .black_russia_gauge import read_frame
from .black_russia_health import arc_fraction
from .black_russia_localizer import ORIGIN, PXM, signal0
from .black_russia_pedals import active, out_of_fuel, pedals
from .black_russia_radar import Uncertain, mini_angle, tile, wrap
from .black_russia_radar import register as relative_fit
from .black_russia_rejoin import AtRest
from .black_russia_road_speeds import RoadSpeeds
from .black_russia_vehicle import bearing
from .black_russia_walk import aim


@dataclass(frozen=True)
class AnchorFrame:
    """One independent guarded native capture. The same opaque session object is required."""

    frame: np.ndarray = field(repr=False)
    ms: int
    capture_seq: int
    session: object = field(repr=False)
    world_hud: bool
    neutral: bool


@dataclass(frozen=True)
class CoordinateAnchor:
    xy: tuple[float, float]
    z: float
    heading: float
    yaw: float
    station: float
    lateral: float
    ground_z: float
    local_pair: tuple[AtRest, AtRest]
    expires_ms: int


def _stamp(*values):
    return all(type(v) is int and v >= 0 for v in values)


def _number(v):
    try:
        return isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v)
    except OverflowError:
        return False


def _check_capture(obs):
    if not isinstance(obs, AnchorFrame):
        raise Uncertain("checkpoint_hud")
    if not _stamp(obs.ms, obs.capture_seq):
        raise Uncertain("checkpoint_expired")
    if not (
        obs.world_hud is True
        and obs.neutral is True
        and (arc_fraction(obs.frame) or 0.0) >= 0.24
        and pedals(obs.frame)
        and not active(obs.frame)
        and not out_of_fuel(obs.frame)
    ):
        raise Uncertain("checkpoint_hud")
    v = read_frame(obs.frame)
    if type(v) is not int or v != 0:
        raise Uncertain("checkpoint_speed")


def _same_stop(a, b):
    if (
        a.session is not b.session
        or np.shares_memory(a.frame, b.frame)
        or np.array_equal(a.frame, b.frame)
    ):
        raise Uncertain("checkpoint_source")
    coordinates.stable(a.frame, b.frame)
    observed = relative_fit(tile(a.frame), tile(b.frame), 0, 12)
    if not (
        observed.score >= 0.64
        and abs(observed.angle) <= 0.8
        and abs(wrap(mini_angle(tile(a.frame)) - mini_angle(tile(b.frame)))) <= 3
        and math.hypot(*observed.translation) <= 0.50
    ):
        raise Uncertain("checkpoint_moved")


def _planar(frame):
    # Keep every native BGR value. Reader computes min/max across channels
    # and benefits from a contiguous plane per channel on these large inputs.
    return np.moveaxis(np.ascontiguousarray(np.moveaxis(frame, -1, 0)), 0, -1)


def _response(reader, before, a, b, request, now, checkpoint):
    if type(reader) is not coordinates.Reader:
        raise Uncertain("checkpoint_reader")
    for item in (before, a, b):
        _check_capture(item)
    if not (
        _stamp(request, now)
        and 0 <= request - before.ms <= 1100
        and request < a.ms
        and b.ms - before.ms <= 20_000
        and 75 <= b.ms - a.ms <= 1100
        and 0 <= now - b.ms <= 390
        and before.capture_seq < a.capture_seq
        and b.capture_seq == a.capture_seq + 1
    ):
        raise Uncertain("checkpoint_expired")
    if (
        before.session is None
        or isinstance(before.session, (str, bytes, Real))
        or before.session is not a.session
        or a.session is not b.session
        or np.shares_memory(before.frame, b.frame)
    ):
        raise Uncertain("checkpoint_source")
    # Keep all of Reader's footer checks, even on a previously visible line.
    image = _planar(before.frame)
    old = reader.history(image)
    for row in reader.rows(image):
        old.add(reader.decode(row))
    c = coordinates.fresh_pair(
        old, reader.latest(_planar(a.frame)), reader.latest(_planar(b.frame))
    )
    if (
        type(checkpoint) is not coordinates.Cords
        or not all(_number(v) for v in (*checkpoint.xy, checkpoint.z, checkpoint.heading))
        or checkpoint != c
    ):
        raise Uncertain("checkpoint_mismatch")
    _same_stop(before, a)
    _same_stop(a, b)
    _same_stop(before, b)
    return c


def _axis(route, c, expected):
    if not isinstance(route, dict) or not _number(expected):
        raise Uncertain("checkpoint_route")
    # Reuse the road survey's schema, arc length and density constraints.
    RoadSpeeds.from_review(route)
    p = np.asarray(route["samples"], dtype=np.float64)
    xy = p[:, :2]
    s = p[:, 3]
    delta = np.diff(xy, axis=0)
    ratio = np.clip(np.sum((c.xy - xy[:-1]) * delta, axis=1) / np.sum(delta**2, axis=1), 0.0, 1.0)
    stations = s[:-1] + ratio * np.diff(s)
    gaps = np.linalg.norm(xy[:-1] + ratio[:, None] * delta - c.xy, axis=1)
    i = int(gaps.argmin())
    station, off = float(stations[i]), float(gaps[i])
    if not (
        12 <= station <= s[-1] - 12
        and abs(station - expected) <= 1.85
        and off <= 1.25
        and not np.any((gaps <= 1.85) & (np.abs(stations - station) > 6))
    ):
        raise Uncertain("checkpoint_position")

    def at(d):
        return np.array([np.interp(station + d, s, t) for t in xy.T])

    axis = at(4) - at(-4)
    if np.linalg.norm(axis) < 7.96:
        raise Uncertain("checkpoint_curve")
    angle = aim(at(-4), at(4), 0)
    if abs(wrap(c.heading + 90 - angle)) > 6 or any(
        abs(aim(at(i), at(i + 2), angle)) > 5 for i in range(-12, 12, 2)
    ):
        raise Uncertain("checkpoint_alignment")
    return station, off, float(np.interp(station, s, p[:, 2])), axis / np.linalg.norm(axis)


def _ground(c, route_z, support_z):
    # The reviewed routing surface can differ slightly from the solid floor.
    # Require exactly one contact level near the route, ignoring distant decks.
    if not callable(support_z):
        raise Uncertain("checkpoint_ground")
    try:
        heights = tuple(islice(support_z(*c.xy), 65))
    except (TypeError, ValueError, OverflowError) as exc:
        raise Uncertain("checkpoint_ground") from exc
    if not 1 <= len(heights) <= 64 or not all(_number(z) for z in heights):
        raise Uncertain("checkpoint_ground")
    close = [float(z) for z in heights if abs(z - route_z) <= 0.25]
    if not close or max(close) - min(close) > 0.04:
        raise Uncertain("checkpoint_layer")
    floor = max(close)
    if abs(c.z - floor - 0.62) > 0.08:
        raise Uncertain("checkpoint_height")
    return floor


def _distinct(roi, raster, pose):
    """Fixed-angle veto for competing map patches. Never move to the best peak."""
    x, y = np.asarray(pose.xy) - offset(pose.yaw)
    u, v = ORIGIN + PXM * x, ORIGIN - PXM * y
    pad = 24
    side = 234 + 2 * pad
    mat = cv2.getRotationMatrix2D((float(u), float(v)), 90 - pose.yaw, 2.0)
    mat[:, 2] += [116 + pad - u, 116 + pad - v]
    chart = cv2.warpAffine(raster, mat, (side, side)).astype(np.float32)
    image, mask = signal0(roi)
    scores = cv2.matchTemplate(chart, image, cv2.TM_CCOEFF_NORMED, mask=mask)
    yy, xx = np.indices(scores.shape) - pad
    radius = np.hypot(xx, yy)
    center = scores[pad, pad]
    if not (
        np.isfinite(scores).all()
        and center >= 0.84
        and scores[radius <= 1].max() == scores.max()
        and center - scores[radius >= 10].max() >= 0.031
    ):
        raise Uncertain("checkpoint_alias")


def _measure(frame, raster, c, axis):
    roi = tile(frame.frame)
    heading = wrap(c.heading + 90)
    p = local_fit(roi, raster, c.xy, heading, acquire=False)
    if not (
        p.broad is False
        and 0.72 <= p.luma <= 1.001
        and 0.68 <= p.detail <= 1.001
        and math.dist(c.xy, p.xy) <= 0.65
        and abs(wrap(p.yaw - heading)) <= 6
        and abs(wrap(bearing(p) - heading)) <= 3
    ):
        raise Uncertain("checkpoint_fit")
    # A confident fit on a long empty road can simply repeat its seed.
    # Require convergence from both directions without using either as a fix.
    for shift in (-3.0, 3.0):
        q = local_fit(roi, raster, c.xy + shift * axis, heading, acquire=False)
        if not (
            q.broad is False
            and 0.72 <= q.luma <= 1.001
            and 0.68 <= q.detail <= 1.001
            and math.dist(p.xy, q.xy) <= 0.32
            and abs(wrap(q.yaw - p.yaw)) <= 0.60
        ):
            raise Uncertain("checkpoint_axis")
    _distinct(roi, raster, p)
    return AtRest(frame.ms, p.xy, bearing(p), p.yaw, p.luma, p.detail, 0, True)


def validate_anchor(
    reader,
    raster,
    route,
    first,
    second,
    *,
    checkpoint,
    before,
    request_ms,
    now_ms,
    expected_s,
    support_z,
    reason,
    released,
    attempted,
) -> CoordinateAnchor:
    """Verify one existing response in a guarded, released scooter session.

    checkpoint is the original, already admitted fresh_pair result.
    expected_s is an independent prior for the stop, never inferred from this
    response. support_z(x,y) returns local physical road heights. request_ms
    starts the already authorized checkpoint window, after the before frame.
    """
    if not (
        released is True
        and attempted is False
        and type(reason) is str
        and reason in ("unobservable_axis", "weak_acquisition")
        and isinstance(raster, np.ndarray)
        and raster.dtype == np.uint8
        and raster.shape == (2 * ORIGIN, 2 * ORIGIN)
    ):
        raise Uncertain("checkpoint_guard")
    c = _response(reader, before, first, second, request_ms, now_ms, checkpoint)
    s, lateral, route_z, axis = _axis(route, c, expected_s)
    ground = _ground(c, route_z, support_z)
    a, b = (_measure(f, raster, c, axis) for f in (first, second))
    if not (
        math.dist(a.xy, b.xy) <= 0.20
        and abs(wrap(a.yaw - b.yaw)) <= 0.8
        and abs(wrap(a.heading - b.heading)) <= 2
    ):
        raise Uncertain("checkpoint_disagreement")
    return CoordinateAnchor(
        c.xy, c.z, wrap(c.heading + 90), b.yaw, s, lateral, ground, (a, b), second.ms + 390
    )
