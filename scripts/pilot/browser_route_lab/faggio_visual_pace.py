"""Scale-free longitudinal feedback for the isolated browser experiment."""

import math
from collections import deque

from motor_worker.route_confirmation import SOFT_VISUAL_MISSES
from motor_worker.vehicle_route import VehicleRouteFollower


class ReachablePoseCandidates:
    """Use the controller's verified progress to veto impossible image hypotheses."""

    motion_envelope = None

    def _allows_verified_center(self, center):
        if self.motion_envelope is None:
            return True
        nearest = self._nearest(center)
        return nearest is None or self.motion_envelope(center, nearest[1], self.last_received)


class RecordedHeadingPreview:
    """Estimate a bounded steering correction from the next recorded headings."""

    MAX_CORRECTION = .20

    def __init__(self, times, rotations, horizon):
        import numpy as np

        self.np = np
        self.times = np.asarray(times, dtype=float)
        views = np.asarray(rotations, dtype=float)
        forward = views[:, 2]
        ahead = np.column_stack([
            np.interp(self.times + horizon, self.times, axis) for axis in forward.T
        ])
        right = np.sum(views[:, 0] * ahead, axis=1)
        along = np.sum(forward * ahead, axis=1)
        # A large change can be a cut or a free-camera move. It does not
        # qualify for anticipatory steering.
        yaw = np.arctan2(right, along)
        self.correction = np.where(
            np.abs(yaw) <= .22, np.clip(2.2 * yaw, -self.MAX_CORRECTION, self.MAX_CORRECTION), 0.)

    def sample(self, local_seconds, *, pursuit=None):
        correction = float(self.np.interp(local_seconds, self.times, self.correction))
        if pursuit is None:
            return correction
        authority = abs(pursuit)
        if pursuit * correction < 0.:
            # A recorded turn can reduce a conflicting measured correction,
            # but it must leave enough steering to follow the current pose.
            tapered = abs(correction) * max(0., 1. - authority / self.MAX_CORRECTION)
            return math.copysign(min(tapered, .5 * authority), correction)
        # Both branches fade to zero as measured steering crosses neutral.
        return math.copysign(min(abs(correction), authority), correction)


class VisualPace:
    """Use one map scale for the recorded and current camera displacements."""

    UNITS_PER_REFERENCE_MEDIAN = 20.
    MAX_SAMPLE_INTERVAL = .45

    def __init__(self, route):
        import numpy as np

        self.np = np
        self.times = np.asarray(route.source_seconds, float)
        trace = np.asarray(route.camera_trace, float)
        rates = np.linalg.norm(np.diff(trace, axis=0), axis=1) / np.diff(self.times)
        moving = rates[rates > max(1e-9, .12 * np.percentile(rates, 90))]
        if not len(moving) or not np.isfinite(rates).all():
            raise ValueError('Visual pace requires a moving camera trace')
        self.scale = self.UNITS_PER_REFERENCE_MEDIAN / float(np.median(moving))
        self.reference = rates * self.scale
        self.midpoints = (self.times[:-1] + self.times[1:]) * .5
        self.samples = deque(maxlen=6)

    def sample(self, ticks):
        at = ticks / 90000
        if at >= self.times[-1]:
            return 0.
        # A median of neighbouring reference rates absorbs one short SfM step
        # without moving the confirmed endpoint or importing a speed reading.
        times = at + self.np.linspace(-.45, .45, 7)
        rates = self.np.interp(times, self.midpoints, self.reference)
        return float(self.np.clip(self.np.median(rates), 0., 100.))

    def preview(self, ticks, horizon_ticks):
        return min(self.sample(ticks + horizon_ticks * index / 4) for index in range(1, 5))

    def observe(self, pose, now):
        if (pose.reason == 'route_repeated_rgb_not_independent'
                and self.samples and 0 <= now - self.samples[-1][0] <= .55):
            # Identical images cannot vote for a pose or update velocity.
            # Preserve the short history across this stationary duplicate.
            return None
        fresh = 0 <= now - pose.received_at <= .25
        measured = pose.state in {'confirming', 'localized'} and pose.center is not None
        if not fresh or not measured or pose.inliers < VehicleRouteFollower.MIN_POSE_INLIERS:
            soft = measured or (pose.state == 'unknown' and pose.reason in SOFT_VISUAL_MISSES)
            if (fresh and soft and self.samples
                    and 0 < pose.received_at - self.samples[-1][0] < self.MAX_SAMPLE_INTERVAL):
                # No speed for this observation. Keep recent measured centres
                # so the next verified pose can recover without a full reset.
                return None
            self.samples.clear()
            return None
        at = pose.received_at
        if self.samples and not 0 < at - self.samples[-1][0] <= self.MAX_SAMPLE_INTERVAL:
            self.samples.clear()
        self.samples.append((at, pose.center))
        while at - self.samples[0][0] > .75:
            self.samples.popleft()
        if len(self.samples) < 3 or at - self.samples[0][0] < .24:
            return None
        times = self.np.array([stamp - at for stamp, _ in self.samples])
        centers = self.np.array([center for _, center in self.samples])
        times -= times.mean()
        velocity = times @ (centers - centers[-1]) / (times @ times)
        return float(self.np.linalg.norm(velocity) * self.scale)


class TerminalVisualPace:
    """Cap the final approach using remaining arc in visual pace units."""

    DECELERATION = 20.
    REACTION_SECONDS = .45
    CREEP_PACE = 3.
    BRAKE_MARGIN = 1.5

    def __init__(self, reference, arc, step):
        self.reference = reference
        self.arc = arc
        self.step = step

    def pace_limit(self, progress):
        # Allow for the age of a visual velocity estimate and the browser
        # decision, then use the remaining distance for deceleration.
        distance = max(0., self.arc[-1] - progress - .5 * self.step) * self.reference.scale
        reaction = self.DECELERATION * self.REACTION_SECONDS
        return max(self.CREEP_PACE, math.sqrt(reaction**2 + 2. * self.DECELERATION * distance) - reaction)

    def _limit(self, ticks, target):
        progress = float(self.reference.np.interp(ticks / 90000., self.reference.times, self.arc))
        if self.arc[-1] - progress <= 3. * self.step:
            # Recorded stationary frames can move the speed preview to zero
            # before the live camera reaches the existing arrival tolerance.
            target = max(target, self.CREEP_PACE)
        return min(target, self.pace_limit(progress))

    def sample(self, ticks):
        return self._limit(ticks, self.reference.sample(ticks))

    def preview(self, ticks, horizon_ticks):
        return self._limit(ticks, self.reference.preview(ticks, horizon_ticks))


class VisualPaceFollower(VehicleRouteFollower):
    """Reuse the pursuit and freshness gates with relative units at the boundary."""

    FULL_THROTTLE_FORWARD_COAST_SECONDS = 4.
    WINDOWED_FORWARD_COAST_SECONDS = 7.
    ALLOW_PENDING_SPEED_STARTUP = False

    def __init__(self, route, reference, *, pace_cap, full_throttle_stress=False,
                 windowed=False, terminal_approach=False, **options):
        super().__init__(route, reference, max_speed_kmh=pace_cap, **options)
        self.MAX_FORWARD_COAST_SECONDS = self.coast_limit(windowed, full_throttle_stress)
        self.terminal_approach = None
        if terminal_approach:
            self.terminal_approach = TerminalVisualPace(reference, self.arc, self.step)
            self.speed_reference = self.terminal_approach

    def observe(self, pose, speed, *, motion_active=None):
        plan = super().observe(pose, speed, motion_active=motion_active)
        approach = self.terminal_approach
        if approach is not None and plan['phase'] == 'following' and plan['targetVisualPace'] > 0.:
            # Request active braking only after the regular pose, speed and
            # steering gates. Arrival remains the original three-pose check.
            pace_limit = approach.pace_limit(pose.progress_units)
            if plan['observedVisualPace'] > pace_limit + approach.BRAKE_MARGIN:
                plan['terminalBrake'] = True
        return plan

    @classmethod
    def coast_limit(cls, windowed, full_throttle_stress):
        # In the chained lab run a neutral coast and the subsequent visual
        # confirmation can take more than five seconds. Distance remains
        # bounded by the recorded envelope and recent measured progress.
        if windowed:
            return cls.WINDOWED_FORWARD_COAST_SECONDS
        if full_throttle_stress:
            return cls.FULL_THROTTLE_FORWARD_COAST_SECONDS
        return VehicleRouteFollower.MAX_FORWARD_COAST_SECONDS

    @classmethod
    def throttle_limit(cls, inliers):
        """Leave acceleration headroom when a fresh pose barely qualifies."""
        reserve = max(0., min(1., (inliers - cls.MIN_POSE_INLIERS) / cls.MIN_POSE_INLIERS))
        return .30 + .70 * reserve

    @staticmethod
    def _speed(sample):
        value = sample.get('visual_pace') if sample else None
        return value if type(value) is float and math.isfinite(value) and 0 <= value <= 100 else None

    @classmethod
    def _startup_speed_pending(cls, sample):
        return (cls.ALLOW_PENDING_SPEED_STARTUP and sample is not None and sample.get('status') == 'accepted'
                and 'visual_pace' in sample and sample['visual_pace'] is None)

    def _reply(self, *args, **kwargs):
        plan = super()._reply(*args, **kwargs)
        plan['schema'] = 'sphere-browser-visual-pace-plan-v1'
        for field, name in (('maxSpeedKmh', 'maxVisualPace'), ('targetSpeedKmh', 'targetVisualPace'),
                            ('observedSpeedKmh', 'observedVisualPace')):
            plan[name] = plan.pop(field)
        return plan
