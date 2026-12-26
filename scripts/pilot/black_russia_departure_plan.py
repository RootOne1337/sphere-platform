"""Rank pre-checked departure corridors using time and displacement, never grant motion.

A rental warning can outlive a long drive around a block.  Path progress, radial
displacement and the HUD confirmation are distinct observations.  This planning
score knows nothing about server-side parking boundaries or eventual rental cost.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .black_russia_clearance import ObjectBox
from .black_russia_radar import Uncertain, wrap
from .black_russia_ride import Envelope


@dataclass(frozen=True)
class DepartureEstimate:
    # Times from the first input, including a short estimate for starting from rest.
    distance: float
    travel: float
    eta: float
    available: float
    max_retreat: float
    # Lower is preferable.  This never substitutes for live obstacle checks.
    side_conflicts: int
    penalty: float

    @property
    def spare(self):
        return self.available - self.eta

    @property
    def score(self):
        return self.eta + self.penalty + self.max_retreat / 2


def _scalar(v, low, high):
    return (
        not isinstance(v, (bool, np.bool_))
        and isinstance(v, (float, int, np.floating, np.integer))
        and math.isfinite(v)
        and low <= v <= high
    )


def _cost_at_rest(line, yaw, observations):
    """Only add a cost when a path points into the same detected sector twice.

    No inferred metric range from a single box bottom, no obstacle exemptions.
    On a short launch the camera trails the rider by roughly five metres.
    """
    if observations is None:
        return 0, 0.0
    if not isinstance(observations, tuple) or len(observations) != 2:
        raise Uncertain("departure_observations")
    f = math.radians(yaw)
    depths = 5 + line @ np.array([math.cos(f), math.sin(f)])
    ray = 1030 * (line @ np.array([math.sin(f), -math.cos(f)])) / np.maximum(1, depths)
    # A heavily skewed trajectory leaves the initial camera field. It still
    # has to be checked dynamically with every fresh observation by the rider.
    mask = (depths > 6) & (np.abs(ray) <= 565)
    if not mask.any():
        raise Uncertain("departure_view")
    costs = []
    for frame in observations:
        if not isinstance(frame, tuple) or len(frame) > 180:
            raise Uncertain("departure_boxes")
        weight = np.zeros(len(ray))
        for b in frame:
            if (
                not isinstance(b, ObjectBox)
                or not _scalar(b.score, 0, 1)
                or not all(_scalar(x, 0, 1920) for x in (b.left, b.right))
                or not all(_scalar(y, 0, 1080) for y in (b.top, b.bottom))
                or b.right <= b.left
                or b.bottom <= b.top
            ):
                raise Uncertain("departure_box")
            if b.own or b.label not in (0, 1, 2, 3, 5, 6, 7) or b.score < 0.32 or b.bottom < 425:
                continue
            # A broad envelope for uncertain positions or a crossing. Use
            # the footprint as a soft ranking feature across the first 25 m.
            left = b.left - 960
            right = b.right - 960
            gap = np.maximum(0, np.maximum(left - ray, ray - right))
            cover = np.clip(1.0 - gap / np.maximum(86.0, 1550 / np.maximum(1, depths)), 0.0, 1.0)
            weight = np.maximum(weight, cover * np.minimum(1.0, b.score + 0.25))
        costs.append(weight)
    envelope = np.minimum(*costs)
    # A crossing object may still be outside this tube on both frames.
    # Increase the penalty over its swept image interval only for a
    # unique pair with a similar footprint. Treat this as a soft cue.
    for b in observations[1]:
        if b.own or b.label not in (0, 1, 2, 3, 5, 6, 7) or b.score < 0.32 or b.bottom < 425:
            continue
        tracks = [
            a
            for a in observations[0]
            if not a.own
            and a.label == b.label
            and a.score >= 0.32
            and abs(a.bottom - b.bottom) <= 23
            and abs((a.right - a.left) - (b.right - b.left)) <= 18
            and abs(a.top - b.top) <= 32
            and abs(a.left - b.left) <= 170
        ]
        if len(tracks) != 1:
            continue
        a = tracks[0]
        u = (a.left + a.right) * 0.5 - 960
        v = (b.left + b.right) * 0.5 - 960
        if abs(u) - abs(v) < 21 or u * v <= 0:
            continue
        horizon = v + np.clip(3 * (v - u), -320, 320)
        swept_gap = np.maximum(0, np.maximum(min(v, horizon) - ray, ray - max(v, horizon)))
        influence = np.clip(1.0 - swept_gap / 128.0, 0.0, 1.0)
        envelope = np.maximum(envelope, influence * min(0.92, b.score + 0.25, a.score + 0.25))
    mutual = envelope[mask]
    return int(np.count_nonzero(mutual > 0.25)), float(4.0 * mutual.mean() + 1.25 * mutual.max())


def assess_departure(env: Envelope, *, heading, camera, distance, available, observations=None):
    """Forecast reaching a sustained radial margin from the actual scooter bay.

    Use a lower measured radius with a margin as the experimental goal.
    available is the remaining warning budget minus setup and a reserve.
    An unreachable test distance is a rejection, never an invitation to raise caps.
    """
    if (
        not isinstance(env, Envelope)
        or not _scalar(heading, -360, 360)
        or not _scalar(camera, -360, 360)
        or abs(wrap(camera - heading)) > 12
        or not _scalar(distance, 10, 160)
        or not _scalar(available, 1, 30)
    ):
        raise Uncertain("departure_inputs")
    c = env.course
    if (
        env.s.shape != env.cap.shape
        or len(env.s) < 3
        or not np.isfinite(env.cap).all()
        or np.any(env.cap <= 0)
        or np.any(env.cap > 43)
        or not np.all(np.diff(env.s) > 0)
    ):
        raise Uncertain("departure_limits")
    s = np.arange(0.0, min(260.0, c.length) + 0.0001, 0.5)
    delta = np.column_stack([np.interp(s, c.s, c.points[:, i]) for i in [0, 1]]) - c.points[0]
    radial = np.linalg.norm(delta, axis=1)
    if len(s) < 21 or abs(wrap(math.degrees(math.atan2(*delta[8, ::-1])) - heading)) > 25:
        raise Uncertain("departure_direction")
    # Require six more metres outside. A hairpin just touching the circle
    # gives no support for a lasting departure.
    candidates = np.flatnonzero(
        np.min(np.lib.stride_tricks.sliding_window_view(radial, 13), axis=1) >= distance
    )
    if not len(candidates):
        raise Uncertain("departure_radius")
    index = int(candidates[0])
    run = s[: index + 1]
    speeds = np.interp(run, env.s, env.cap)
    launch = np.interp(run, [0, 13, 32, 42], [17, 24, 36, 43])
    # Approximate acceleration and losses from neutral ticks. Estimate
    # duration under lower caps only, never modify the live envelope.
    desired = np.minimum(launch, speeds)
    effective = np.maximum(desired * 0.52, desired - 2.25) / 3.6
    v2 = np.minimum.accumulate((effective**2 - 2 * 2.7 * run))
    v = np.sqrt(np.maximum(0.0, np.minimum(2 * 2.7 * run, v2 + 2 * 2.7 * run)))
    eta = float(0.3 + np.sum(2 * np.diff(run) / np.maximum(0.05, v[1:] + v[:-1])))
    earlier = radial[: index + 1]
    retreat = float(np.max(np.maximum.accumulate(earlier) - earlier))
    hits, cost = _cost_at_rest(delta[6:51], camera, observations)
    return DepartureEstimate(
        float(distance), float(run[-1]), eta, float(available), retreat, hits, cost
    )


def prefer_exit(options):
    """Return one index into the already certified list. The rider keeps veto power."""
    valid = []
    reference = None
    for i, plan in enumerate(options):
        if not isinstance(plan, DepartureEstimate) or not all(
            _scalar(x, 0, 10000)
            for x in (
                plan.distance,
                plan.travel,
                plan.eta,
                plan.max_retreat,
                plan.penalty,
                plan.available,
            )
        ):
            raise Uncertain("departure_options")
        if (
            not 10 <= plan.distance <= 160
            or not 1 <= plan.available <= 30
            or not plan.distance - 1.0e-6 <= plan.travel <= 260
            or not plan.eta > 0
            or type(plan.side_conflicts) is not int
            or not 0 <= plan.side_conflicts <= 45
        ):
            raise Uncertain("departure_options")
        if reference is None:
            reference = (plan.distance, plan.available)
        if reference != (plan.distance, plan.available):
            raise Uncertain("departure_comparison")
        if plan.spare >= 0 and plan.max_retreat <= 4:
            valid.append((plan.score, i))
    if not valid:
        raise Uncertain("departure_budget")
    return min(valid)[1]
