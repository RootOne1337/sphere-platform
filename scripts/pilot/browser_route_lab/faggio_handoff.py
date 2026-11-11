"""Gate movement between independently reconstructed windows of one recording."""

import math
from threading import Lock


class FrameDescriptors:
    """Share one extraction for the same RGB and mask, only within one tick."""

    def __init__(self):
        self.lock = Lock()
        self.result = None

    def get(self, extract):
        with self.lock:
            if self.result is not None:
                return self.result, True
            self.result = extract()
            return self.result, False


def source_time(driver, pose, start_seconds):
    if pose.state != 'localized' or pose.progress_units is None:
        return None
    return start_seconds + float(driver.np.interp(pose.progress_units, driver.arc, driver.route.source_seconds))


class FaggioHandoff:
    """Require two fresh geometric votes and a ready incoming controller."""

    MAX_TERMINAL_HOLD_SECONDS = .75
    PRIMARY_WARMUP_SECONDS = 1.5

    def __init__(self, overlap):
        import numpy as np

        if not overlap['passed']:
            raise ValueError('Browser drive requires a verified overlap')
        self.first, self.last = overlap['firstSharedSeconds'], overlap['lastSharedSeconds']
        mapping = overlap['nextToPrevious']
        self.rotation = np.asarray(mapping['rotation'])
        self.translation = np.asarray(mapping['translation'])
        self.scale = mapping['scale']
        self.max_distance = 2. * overlap['previousReferenceStep']
        self.previous = None
        self.last_geometry = None
        self.terminal_hold_at = None

    def can_warm_primary(self, source_seconds):
        """Allow a fresh descriptor tracker to collect evidence before the seam."""
        return (source_seconds is not None
                and self.first - self.PRIMARY_WARMUP_SECONDS <= source_seconds < self.last - .5)

    def hold_for_transition(self, plan, source_seconds, now):
        """Allow a short neutral wait for a second map to confirm a recovered pose."""
        if self.terminal_hold_at is None:
            if (plan['phase'] != 'stopped'
                    or plan['reason'] not in {'vehicle_progress_discontinuity', 'vehicle_pose_discontinuity'}
                    or source_seconds is None or not self.first + .5 <= source_seconds <= self.last - .5):
                return False
            self.terminal_hold_at = now
        return 0 <= now - self.terminal_hold_at < self.MAX_TERMINAL_HOLD_SECONDS

    def observe(self, before, after, before_time, after_time, age_ms, next_plan):
        import numpy as np

        self.last_geometry = None
        if (not 0 <= age_ms < 250 or before_time is None or after_time is None
                or not self.first <= before_time <= self.last - .5
                or not self.first <= after_time <= self.last
                or abs(before_time - after_time) > .45
                or before.receiver_sequence != after.receiver_sequence
                or before.source_rgb_sha256 != after.source_rgb_sha256):
            self.previous = None
            return None

        previous_center = np.asarray(before.center)
        next_center = self.scale * (self.rotation @ np.asarray(after.center)) + self.translation
        distance = float(np.linalg.norm(previous_center - next_center))
        previous_view = np.asarray(before.rotation).reshape(3, 3)
        next_view = np.asarray(after.rotation).reshape(3, 3) @ self.rotation.T
        angle = math.degrees(math.acos(np.clip((np.trace(previous_view.T @ next_view) - 1) / 2, -1, 1)))
        agreed = distance <= self.max_distance and angle <= 8.
        self.last_geometry = dict(positionDifference=distance, orientationDifferenceDegrees=angle, agreed=agreed)
        if not agreed:
            self.previous = None
            return None
        previous = self.previous
        current = (before.received_at, before.source_rgb_sha256)
        if previous and current[1] == previous[1]:
            return None
        self.previous = current
        if (previous and 0 < current[0] - previous[0] <= .5
                and next_plan['phase'] == 'following' and next_plan['speedAccepted']):
            return dict(positionDifference=distance, orientationDifferenceDegrees=angle,
                        previousSourceSeconds=before_time, nextSourceSeconds=after_time)
        return None
