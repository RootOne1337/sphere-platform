"""Signed native trigger demand for the browser Faggio experiment."""

import math


class AnalogPedals:
    def __init__(self, speed_cap, *, coast_first=False, visual_pace=False, smooth_visual=False):
        if smooth_visual and not (coast_first and visual_pace):
            raise ValueError('Smooth pedals require coast-first visual pace')
        self.speed_cap = speed_cap
        self.coast_first = coast_first
        self.visual_coast = coast_first and visual_pace
        self.smooth_visual = smooth_visual
        self.reset()

    def reset(self):
        self.integral = 0.
        self.previous_time = None
        self.previous_speed = None
        self.acceleration = 0.
        self.cap_exceeded_since = None
        self.braking = False
        self.brake_started_at = None
        self.brake_ready_at = 0.
        self.filtered_pace = None
        self.throttle = 0.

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
        if self.smooth_visual:
            return self._smooth_demand(target, speed, elapsed, now)
        if self.visual_coast:
            return self._visual_demand(target, speed, elapsed, now)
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

    def _visual_demand(self, target, pace, elapsed, now):
        target = min(target, self.speed_cap)
        predicted = max(0., pace + .5 * self.acceleration)
        brake = self._visual_brake(target, pace, predicted, elapsed, now)
        if brake is not None:
            return brake
        trim = max(0., min(1., (target + 2. - predicted) / 4.))
        elapsed = min(.25, max(0., elapsed))
        if trim < .4:
            self.integral *= 1. - 2. * elapsed
        else:
            self.integral = max(-.12, min(.18, self.integral + .012 * (target - predicted) * elapsed))
        demand = .18 + .009 * target + .055 * (target - predicted) + self.integral
        return trim * max(0., min(1., demand))

    def _smooth_demand(self, target, pace, elapsed, now):
        target = min(target, self.speed_cap)
        if self.filtered_pace is None or not 0. < elapsed <= .4:
            self.filtered_pace, self.throttle, self.integral = pace, 0., 0.
        dt = min(.25, max(0., elapsed))
        self.filtered_pace += -math.expm1(-dt / .24) * (pace - self.filtered_pace)
        brake = self._visual_brake(target, pace, self.filtered_pace, elapsed, now)
        if brake is not None or pace >= self.speed_cap or self.filtered_pace - target >= 4.:
            self.throttle = 0.
            self.integral = min(self.integral, 0.)
            return 0. if brake is None else brake
        # Small changes in pose-derived pace should trim a held throttle.
        # Use the unfiltered limit for immediate lift and keep brake authority.
        error = target - self.filtered_pace
        self.integral = max(-.15, min(.18, self.integral + .018 * error * dt))
        desired = max(0., min(1., .18 + .008 * target + .047 * error + self.integral))
        self.throttle += max(-2.0 * dt, min(1.35 * dt, desired - self.throttle))
        return self.throttle

    def _visual_brake(self, target, pace, predicted, elapsed, now):
        excess = min(pace, predicted) - target
        if excess < max(4., .22 * target):
            self.cap_exceeded_since = None
        elif self.cap_exceeded_since is None or elapsed > .4:
            self.cap_exceeded_since = now
        # The pose-based pace estimate trails actual deceleration. Brake for
        # a short interval, then let the next observations settle on coast.
        if self.brake_started_at is not None:
            if excess > 2. and now - self.brake_started_at < .22 and elapsed <= .4:
                return -.16
            self.brake_started_at = None
            self.brake_ready_at = now + .45
        if (self.cap_exceeded_since is not None and now >= self.brake_ready_at
                and (now - self.cap_exceeded_since >= .32 or excess >= 8.)):
            self.integral = 0.
            self.brake_started_at = now
            return -.16
        return None
