"""Forward scooter approximation in game metres, degrees, seconds, HUD km/h.

Each step propagates a sampled state under a requested constant command. This is
a standalone simulator, with no I/O, inverse controller or device dependencies.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Iterable


@dataclass(frozen=True, slots=True)
class Params:
    gas_delay: float = 0.145
    release_delay: float = 0.140
    brake_delay: float = 0.170
    steer_delay: float = 0.300
    travel_delay: float = 0.160
    gas_low: float = 31.6
    gas_high: float = 14.8
    blend_start: float = 12.5
    blend_end: float = 16.5
    coast: float = 10.6
    brake: float = 55.5
    slope_loss: float = 65.0
    turn_loss: float = 0.055
    dead_zone: float = 10.0
    saturation: float = 55.0
    yaw_gain: float = 0.72
    yaw_low: float = 0.035
    yaw_high: float = 0.025
    course_bias: float = 1.45
    course_lead: float = 0.19
    speed_bias: float = 0.5


DEFAULT = Params()


@dataclass(frozen=True, slots=True)
class State:
    """Heading zero is +X; positive 90 degrees is +Y. Internal fields carry actuator lag."""

    x: float
    y: float
    heading: float
    speed: float
    power: int = 0
    steer: float = 0.0
    travel_steer: float = 0.0
    requested_power: int = 0
    requested_steer: float = 0.0
    pending: tuple[tuple[float, int, float], ...] = ()

    @property
    def in_speed_range(self) -> bool:
        """Check the observed speed range. Also stop a rollout on earlier excursions."""
        return 0 <= self.speed <= 32


def grade_at(samples, along: float, span: float = 3.0) -> float:
    """Local slope from an ordered sequence of x,y,z,s rows, using that route's own s.

    Raises for a missing or invalid station. Grade is a ratio, not a percent.
    """
    if len(samples) < 2 or not (0 < span <= 50) or not samples[0][3] <= along <= samples[-1][3]:
        raise ValueError("invalid road station")

    def height(s):
        lo, hi = 0, len(samples) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if samples[mid][3] <= s:
                lo = mid
            else:
                hi = mid
        z0, s0 = samples[lo][2:4]
        z1, s1 = samples[hi][2:4]
        if not s0 <= s <= s1 or s1 <= s0:
            raise ValueError("unusable road profile")
        return z0 + (z1 - z0) * ((s - s0) / (s1 - s0))

    a = max(samples[0][3], along - span)
    b = min(samples[-1][3], along + span)
    if b <= a:
        raise ValueError("empty road profile")
    rise = float((height(b) - height(a)) / (b - a))
    if not math.isfinite(rise):
        raise ValueError("missing road heights")
    return rise


def _axis(v):
    return min(1.0, max(0.0, v))


def _drive(v, p, loss, m):
    if p == 0:
        return -m.coast - loss
    if p < 0:
        return -m.brake - loss
    if v < m.blend_start:
        return m.gas_low - loss
    if v >= m.blend_end:
        return m.gas_high - loss
    return (
        m.gas_low
        + (m.gas_high - m.gas_low) * (v - m.blend_start) / (m.blend_end - m.blend_start)
        - loss
    )


def _wheel(steer, m):
    if steer > m.dead_zone:
        return m.dead_zone - min(steer, m.saturation)
    if steer < -m.dead_zone:
        return -m.dead_zone - max(steer, -m.saturation)
    return 0.0


def _advance(x, y, h, v, d, p, w, z, grade, m):
    loss = m.slope_loss * grade + m.turn_loss * max(0.0, abs(z) - 14.0)
    if v <= 0 and p <= 0:
        return x, y, h, 0.0
    acc = _drive(v, p, loss, m)
    if p > 0 and v < m.blend_end and v + d * acc > m.blend_start:
        # A midpoint evaluation avoids assigning a whole pulse to the low gear.
        acc = _drive(v + 0.5 * d * acc, p, loss, m)
    end = max(0.0, v + d * acc)
    if end == 0 and acc < 0:
        d = min(d, v / (-acc))
    avg = 0.5 * (end + v)
    gain = (
        m.yaw_gain + m.yaw_low * min(4.0, avg - 12.0) + m.yaw_high * max(0.0, min(12.0, avg - 16.0))
    ) * _axis(avg / 4.0)
    dh = d * _wheel(w, m) * gain
    bearing = math.radians(h + 0.5 * dh + m.course_bias + m.course_lead * _wheel(z, m) * gain)
    distance = (avg + m.speed_bias * _axis(avg / 2.0)) * d / 3.6
    return x + math.cos(bearing) * distance, y + math.sin(bearing) * distance, h + dh, end


def step(
    state: State,
    power: int,
    steer: float,
    dt: float,
    params: Params = DEFAULT,
    *,
    grade: float = 0.0,
) -> State:
    """Apply one command at capture time for dt seconds and return a new State.

    power = 1 gas, 0 coast, -1 service braking without reverse.
    Negative steer increases heading (screen left). grade = rise/run, e.g.
    0.05 for a 5 percent climb. Use a single parameter set for the whole replay.
    """
    if power not in (-1, 0, 1) or not -100 <= steer <= 100 or not 0 < dt <= 10:
        raise ValueError("invalid command, steering or duration")
    if (
        not -0.3 <= grade <= 0.3
        or not 0 <= state.speed <= 500
        or not all(math.isfinite(a) for a in (state.x, state.y, state.heading))
    ):
        raise ValueError("invalid state or grade")
    m = params
    p, w, z = state.power, state.steer, state.travel_steer
    x, y, h, v = state.x, state.y, state.heading, state.speed
    pending = list(state.pending)
    if power != state.requested_power:
        delay = m.gas_delay if power > 0 else m.brake_delay if power < 0 else m.release_delay
        # A later pedal request cannot release an older delayed press out of order.
        if pending and any(axis == 0 and t >= delay for t, axis, _ in pending):
            pending = [e for e in pending if e[1] != 0 or e[0] < delay]
        pending.append((delay, 0, power))
    if steer != state.requested_steer:
        pending.append((m.steer_delay, 1, steer))
        pending.append((m.travel_delay, 2, steer))
    pending.sort()
    before = 0.0
    future = []
    for t, axis, target in pending:
        if t > dt + 1.0e-10:
            future.append((t - dt, axis, target))
            continue
        while t > before + 1.0e-10:
            d = min(t - before, 0.08 if p > 0 else 0.2)
            x, y, h, v = _advance(x, y, h, v, d, p, w, z, grade, m)
            before += d
        if axis == 0:
            p = target
        elif axis == 1:
            w = target
        else:
            z = target
    while dt > before + 1.0e-10:
        d = min(dt - before, 0.08 if p > 0 else 0.2)
        x, y, h, v = _advance(x, y, h, v, d, p, w, z, grade, m)
        before += d
    return State(x, y, (h + 180.0) % 360.0 - 180.0, v, p, w, z, power, steer, tuple(future))


def seed(
    x: float,
    y: float,
    heading: float,
    speed: float,
    history: Iterable[tuple[int, float, float]] = (),
    params: Params = DEFAULT,
) -> State:
    """Restore command lag at a measured pose. Tuples are oldest first.

    history=[(1, -22, .18), (0, 0, .08)] denotes an 180 ms press and then
    80 ms neutral immediately before this sample. Earlier input is neutral.
    The supplied pose and speed are not advanced.
    """
    s = State(x, y, heading, speed)
    for power, steer, duration in history:
        s = step(s, power, steer, duration, params)
        s = replace(s, x=x, y=y, heading=heading, speed=speed)
    return s
