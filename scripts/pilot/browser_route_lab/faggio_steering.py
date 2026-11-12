"""Damp small straight-line steering corrections in the browser driving lab."""

import math


def route_turn_demand(driver, pose):
    """Estimate how quickly steering should respond using the current route pose."""
    if pose.state != 'localized' or pose.progress_units is None or pose.rotation is None:
        return 0.

    np = driver.np
    progress, step = pose.progress_units, driver.step
    start = driver._point_at_arc(max(0., progress - step))
    middle = driver._point_at_arc(min(driver.total, progress + step))
    finish = driver._point_at_arc(min(driver.total, progress + 4. * step))
    rotation = np.asarray(pose.rotation, dtype=float).reshape(3, 3)
    near_x, near_z = (rotation @ (middle - start))[[0, 2]]
    far_x, far_z = (rotation @ (finish - middle))[[0, 2]]

    bend = 0.
    if min(math.hypot(near_x, near_z), math.hypot(far_x, far_z)) >= .25 * step:
        yaw = math.atan2(near_z * far_x - near_x * far_z, near_x * far_x + near_z * far_z)
        bend = (abs(yaw) - math.radians(3.)) / math.radians(15.)
    departure = ((pose.cross_track_units or 0.) / step - .5) / .75
    return max(0., min(1., max(bend, departure)))


class SteeringStabilizer:
    """Filter current qualified commands in normalized native steering units."""

    MAX_CONTINUOUS_INTERVAL = .25
    INITIAL_INTERVAL = .125

    def __init__(self):
        self.reset()

    def reset(self):
        self._at = None
        self._value = 0.

    def update(self, command, *, timestamp, permitted, turn_demand=0.):
        """Use capture seconds and release immediately when input is blocked."""
        if not permitted or not math.isfinite(timestamp) or not -1. <= command <= 1.:
            self.reset()
            return 0.

        elapsed = self.INITIAL_INTERVAL if self._at is None else timestamp - self._at
        if elapsed <= 0.:
            self._value = 0.
            return 0.
        self._at = timestamp
        if elapsed > self.MAX_CONTINUOUS_INTERVAL:
            self._value = 0.
            elapsed = self.INITIAL_INTERVAL

        # Treat a large current correction as urgent even with little preview.
        magnitude = abs(command)
        strong_command = .65 * max(0., min(1., (magnitude - .20) / .35))
        urgency = max(strong_command, min(1., turn_demand))
        time_constant = .20 - .165 * urgency
        weight = -math.expm1(-elapsed / time_constant)
        attenuation = 1. - .60 * (1. - urgency) * max(0., 1. - magnitude / .12)
        self._value += weight * (command * attenuation - self._value)

        # A past command cannot continue turning against the current pose or
        # keep more steering than the current pursuit requests as it unwinds.
        if self._value * command <= 0.:
            self._value = 0.
        elif abs(self._value) > magnitude:
            self._value = command
        return self._value if abs(self._value) >= .018 * (1. - urgency) else 0.
