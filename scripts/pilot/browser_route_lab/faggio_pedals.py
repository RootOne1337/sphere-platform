"""Signed native trigger demand for the browser Faggio experiment."""

import math


class AnalogPedals:
    def __init__(self, speed_cap, *, coast_first=False):
        self.speed_cap = speed_cap
        self.coast_first = coast_first
        self.reset()

    def reset(self):
        self.integral = 0.
        self.previous_time = None
        self.previous_speed = None
        self.acceleration = 0.
        self.cap_exceeded_since = None
        self.braking = False

    def demand(self, target, speed, now, *, qualified):
        if not qualified or target is None or not math.isfinite(target) or target <= .25:
            self.reset()
            return 0.
        if speed is None or not math.isfinite(speed) or speed < 0:
            self.reset()
            return 0.
        elapsed = 0. if self.previous_time is None else now - self.previous_time
        if .05 <= elapsed <= .4:
            trend = max(-12., min(12., (speed - self.previous_speed) / elapsed))
            self.acceleration = .65 * self.acceleration + .35 * trend
        else:
            self.acceleration = 0.
        self.previous_time, self.previous_speed = now, speed
        predicted = speed + .22 * max(0., self.acceleration)
        throttle_scale = 1.
        if self.coast_first:
            excess = speed - self.speed_cap
            if excess <= 0:
                self.cap_exceeded_since = None
            elif self.cap_exceeded_since is None or elapsed > .4:
                self.cap_exceeded_since = now
            prolonged = self.cap_exceeded_since is not None and now - self.cap_exceeded_since >= .35
            deficit = speed - min(target, self.speed_cap)
            self.braking = excess >= 3. or prolonged or deficit >= (1.5 if self.braking else 4.)
            if self.braking:
                self.integral = min(0., self.integral)
                return -min(.45, .10 + .045 * max(excess, deficit))
            throttle_scale = min(1., max(0., (self.speed_cap - predicted) / 1.7))
        elif speed > self.speed_cap:
            self.integral = min(0., self.integral)
            return -min(.45, .10 + .055 * (speed - self.speed_cap))
        if predicted >= self.speed_cap:
            self.integral = min(0., self.integral)
            return 0.
        target = min(target, .97 * self.speed_cap)
        error = target - speed
        if not self.coast_first and error < -2.:
            self.integral = min(0., self.integral)
            return -min(.45, .12 + .045 * (-error - 2.))
        self.integral = max(-.25, min(.25, self.integral + .012 * error * min(.25, max(0., elapsed))))
        feedforward = .13 + .009 * target
        demand = max(0., min(1., feedforward + .052 * error + self.integral))
        return throttle_scale * demand if not self.coast_first or error > -1. else 0.
