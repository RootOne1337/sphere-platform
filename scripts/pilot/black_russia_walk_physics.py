"""Passive 2-D walking replay calibrated from timestamped observations.

Use step(State(x, y, yaw), cmd, dt). Commands are signed degrees in [-21, 21],
with trace values divided by 100. Use 0 for forward or None for release. dt is seconds.
x,y are metres, yaw is camera heading (east=0, north=90). No I/O or dependencies.

The free-run model has no walls, other players, grade, shifts, camera swipes,
or server events. Break the replay at any gap or external intervention.
The time profile after release is a convention. Only final displacement was logged.
"""

import math
from dataclasses import dataclass, field, replace
from numbers import Real

RUN_SPEED = 4.30
DIRECTION_DELAY = 0.091
DIRECTION_TAU = 0.051
DIRECTION_GAIN = 1.479
CAMERA_DELAY = 0.162
CAMERA_TAU = 0.122
RELEASE_DELAY = 0.1
RELEASE_DECEL_TIME = 0.31


def _finite(x):
    return isinstance(x, Real) and not isinstance(x, bool) and math.isfinite(x)


def _wrap(degrees):
    return (degrees + 180.0) % 360.0 - 180.0


def _camera_target(command):
    # Odd piecewise linear regression. Units are degrees per second.
    a = abs(command)
    rate = 0.5623 * max(a - 1.0, 0.0) + 0.1585 * max(a - 5.0, 0.0) + 0.2640 * max(a - 11.0, 0.0)
    return math.copysign(rate, command)


def _ramp(t, a, b):
    return min(1.0, max(0.0, (t - a) / (b - a)))


def _speed(t, initial_speed, active):
    if not active:
        return initial_speed * (1.0 - _ramp(t, RELEASE_DELAY, RELEASE_DELAY + RELEASE_DECEL_TIME))
    # Measured low-speed motion precedes full running.
    onset = 0.4 * _ramp(t, 0.150, 0.230) + 0.6 * _ramp(t, 0.570, 0.745)
    return initial_speed + (RUN_SPEED - initial_speed) * onset


@dataclass(frozen=True, slots=True)
class State:
    x: float
    y: float
    yaw: float
    v: float = 0.0
    distance: float = 0.0
    _rate: float = field(default=0.0, repr=False)
    offset: float = 0.0
    _clock: float = field(default=0.0, repr=False)
    _age: float = field(default=0.0, repr=False)
    _initial: float = field(default=0.0, repr=False)
    _active: bool = field(default=False, repr=False)
    _events: tuple = field(default=(), repr=False)

    def __post_init__(self):
        if not all(
            map(
                _finite,
                (
                    self.x,
                    self.y,
                    self.yaw,
                    self.v,
                    self.distance,
                    self._rate,
                    self.offset,
                    self._clock,
                    self._age,
                    self._initial,
                ),
            )
        ):
            raise ValueError("non-finite state")
        if not 0 <= self.v <= RUN_SPEED or self.distance < 0:
            raise ValueError("invalid speed or distance")

    @property
    def xy(self):
        return self.x, self.y

    @property
    def bearing(self):
        return _wrap(self.yaw + self.offset) if self.v > 0 else None

    @property
    def yaw_rate(self):
        return self._rate * self.v / RUN_SPEED


def reanchor(state, x, y, yaw):
    """Replace observed pose only, preserving free-running speed and command lag.

    Requires a continuous trace. For a gap, collision, or external camera turn,
    stop the replay. Start another State only from a new stationary observation.
    """
    if not isinstance(state, State):
        raise TypeError("state must be a State")
    if not all(map(_finite, (x, y, yaw))):
        raise ValueError("invalid observed pose")
    return replace(state, x=x, y=y, yaw=_wrap(yaw))


def step(state, cmd, dt):
    """Advance with constant input for dt seconds. The input state is immutable.

    Preserve the returned State for every later interval. distance is a planar
    odometer; it is not the trace's route-relative projection s.
    """
    if not isinstance(state, State):
        raise TypeError("state must be a State")
    if not _finite(dt) or dt < 0:
        raise ValueError("dt must be a nonnegative finite number of seconds")
    if cmd is not None and (not _finite(cmd) or abs(cmd) > 21.0):
        raise ValueError("expected degrees in [-21,21] or None")
    if dt == 0:
        return state
    active = cmd is not None
    changed = active != state._active or not state._events
    initial = state.v if changed else state._initial
    age = 0.0 if changed else state._age
    t0 = state._clock
    t1 = t0 + float(dt)
    command = float(cmd) if active else 0.0
    events = state._events
    if not events or events[-1][1] != command:
        events += ((t0, command),)

    # Split exactly at sampled command changes and at acceleration knots.
    # A short integration interval limits curvature error during sharp exits.
    knots = {t0, t1}
    for t, _ in events:
        for lag in (DIRECTION_DELAY, CAMERA_DELAY):
            if t0 < t + lag < t1:
                knots.add(t + lag)
    for mark in (
        (0.150, 0.230, 0.570, 0.745)
        if active
        else (RELEASE_DELAY, RELEASE_DELAY + RELEASE_DECEL_TIME)
    ):
        t = t0 + (mark - age)
        if t0 < t < t1:
            knots.add(t)
    times = sorted(knots)

    def sample(t):
        for start, value in reversed(events):
            if start <= t:
                return value
        return 0.0

    x, y, yaw = state.x, state.y, state.yaw
    distance, rate, offset = state.distance, state._rate, state.offset
    for a, b in zip(times, times[1:]):
        if not active and age + (a - t0) >= RELEASE_DELAY + RELEASE_DECEL_TIME - 1e-10:
            rate = offset = 0.0
            break
        mid = (a + b) * 0.5
        target_offset = DIRECTION_GAIN * sample(mid - DIRECTION_DELAY)
        target_rate = _camera_target(sample(mid - CAMERA_DELAY))
        # After 32 time constants a held input is indistinguishable from steady
        # to floating-point pose accuracy. Handle long holds as a circular arc.
        span = min(b - a, 4.0)
        count = max(1, math.ceil(span * 80))
        h = span / count
        od = math.exp(-0.5 * h / DIRECTION_TAU)
        rd = math.exp(-0.5 * h / CAMERA_TAU)
        for k in range(count):
            speed = _speed(age + (a - t0) + (k + 0.5) * h, initial, active)
            ds = h * speed
            move_offset = target_offset + (offset - target_offset) * od
            mid_rate = target_rate + (rate - target_rate) * rd
            dyaw = mid_rate * ds / RUN_SPEED
            bearing = math.radians(yaw + 0.5 * dyaw + move_offset)
            x += ds * math.cos(bearing)
            y += ds * math.sin(bearing)
            yaw += dyaw
            distance += ds
            offset = target_offset + (move_offset - target_offset) * od
            rate = target_rate + (mid_rate - target_rate) * rd
        tail = b - a - span
        if tail > 0.0:
            ds = RUN_SPEED * tail
            dyaw = target_rate * tail
            phi = math.radians(dyaw * 0.5)
            chord = ds * (math.sin(phi) / phi if phi else 1.0)
            direction = math.radians(yaw + target_offset) + phi
            x += chord * math.cos(direction)
            y += chord * math.sin(direction)
            distance += ds
            yaw += dyaw
            rate, offset = target_rate, target_offset
    age += float(dt)
    v = _speed(age, initial, active)
    if not active and v == 0.0:
        rate = offset = 0.0
        events = ()
    while len(events) > 1 and events[1][0] <= t1 - CAMERA_DELAY:
        events = events[1:]
    return State(x, y, _wrap(yaw), v, distance, rate, offset, t1, age, initial, active, events)


def replay(state, rows):
    """Return one State per continuous archived row, starting with state.

    Start at the first stick command. A row describes the following interval
    with integer cmd in hundredths of a degree. Missing cmd is allowed only on
    the final observation. No pose corrections and no invented release tail.
    """
    if not isinstance(state, State):
        raise TypeError("state must be a State")
    poses = []
    prev = None
    for row in rows:
        if not isinstance(row, dict) or any(type(row.get(k)) is not int for k in ("ms", "seq")):
            raise ValueError("ms and seq must be integers")
        if "cmd" in row and (type(row["cmd"]) is not int or abs(row["cmd"]) > 2100):
            raise ValueError("logged cmd must be signed integer hundredths in [-2100,2100]")
        if prev is not None:
            interval = row["ms"] - prev["ms"]
            if row["seq"] != prev["seq"] + 1 or not 0 < interval <= 600:
                raise ValueError("broken or stale trace")
            if "cmd" not in prev:
                raise ValueError("no command for an observed interval")
            state = step(state, prev["cmd"] * 0.01, interval * 0.001)
        poses.append(state)
        prev = row
    if not poses:
        raise ValueError("empty trace")
    return tuple(poses)
