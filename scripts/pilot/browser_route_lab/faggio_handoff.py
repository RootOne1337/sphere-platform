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
    """Require two fresh common frames after both visual controllers confirm."""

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

    def observe(self, before, after, before_time, after_time, age_ms, next_plan):
        import numpy as np

        if (not 0 <= age_ms < 250 or before_time is None or after_time is None
                or not self.first + .5 <= before_time <= self.last - .5
                or not self.first <= after_time <= self.last
                or abs(before_time - after_time) > .45
                or before.receiver_sequence != after.receiver_sequence
                or before.source_rgb_sha256 != after.source_rgb_sha256
                or next_plan['phase'] != 'following' or not next_plan['speedAccepted']):
            self.previous = None
            return None

        previous_center = np.asarray(before.center)
        next_center = self.scale * (self.rotation @ np.asarray(after.center)) + self.translation
        distance = float(np.linalg.norm(previous_center - next_center))
        previous_view = np.asarray(before.rotation).reshape(3, 3)
        next_view = np.asarray(after.rotation).reshape(3, 3) @ self.rotation.T
        angle = math.degrees(math.acos(np.clip((np.trace(previous_view.T @ next_view) - 1) / 2, -1, 1)))
        if not distance <= self.max_distance or not angle <= 8.:
            self.previous = None
            return None
        previous = self.previous
        current = (before.received_at, before.source_rgb_sha256)
        if previous and current[1] == previous[1]:
            return None
        self.previous = current
        if previous and 0 < current[0] - previous[0] <= .5:
            return dict(positionDifference=distance, orientationDifferenceDegrees=angle,
                        previousSourceSeconds=before_time, nextSourceSeconds=after_time)
        return None
