"""Bridge short dips in recorded camera pace on a verified straight trace."""

import math

from scripts.pilot.browser_route_lab.faggio_visual_pace import VisualPace


class StraightVisualPace(VisualPace):
    """An opt-in reference profile for the browser driving lab."""

    SAMPLE_SECONDS = .025
    MIN_DIP_SECONDS = .15
    MAX_DIP_SECONDS = 1.1
    SHOULDER_SECONDS = .30
    MIN_MOVING_PACE = 6.
    MIN_DIP_PACE = 2.
    MAX_PACE_LIFT = 4.
    MAX_DIP_FRACTION = .42
    PACE_NOISE = .30
    MIN_SHOULDER_FRACTION = .92
    # Distances in the same scale as visual pace. The forward span includes
    # the extra half-second from the follower's slower-speed preview.
    ARC_BEFORE = 12.
    ARC_AFTER = 28.
    CHORD_SPACING = 6.
    MIN_CHORD_FRACTION = .985
    MIN_DIRECTION_COSINE = math.cos(math.radians(12.))

    def __init__(self, route):
        super().__init__(route)
        np = self.np
        self.profile_times = np.arange(
            self.times[0], self.times[-1] + self.SAMPLE_SECONDS / 2., self.SAMPLE_SECONDS)
        self.profile_lift = np.zeros_like(self.profile_times)
        sample_raw = super().sample
        raw = np.array([sample_raw(round(at * 90000.)) for at in self.profile_times])
        radius = round(self.MAX_DIP_SECONDS / (2. * self.SAMPLE_SECONDS))
        shoulder_samples = round(self.SHOULDER_SECONDS / self.SAMPLE_SECONDS)
        # A local max followed by a local min fills a depression only when
        # there is recorded support on both sides within MAX_DIP_SECONDS.
        peaks = self._neighborhoods(raw, radius).max(axis=1)
        filled = self._neighborhoods(peaks, radius).min(axis=1)
        lift = filled - raw
        edges = np.flatnonzero(np.diff(np.r_[False, lift > self.PACE_NOISE, False]))
        trace = np.asarray(route.camera_trace, float) * self.scale
        arc = np.r_[0., np.linalg.norm(np.diff(trace, axis=0), axis=1).cumsum()]
        for start, stop in edges.reshape(-1, 2):
            duration = (stop - start - 1) * self.SAMPLE_SECONDS
            if not self.MIN_DIP_SECONDS <= duration <= self.MAX_DIP_SECONDS:
                continue
            if start < shoulder_samples or stop + shoulder_samples > len(raw):
                continue
            trough = raw[start:stop].min()
            restored = filled[start:stop].max()
            if (lift[start:stop].max() < self.MIN_DIP_PACE
                    or trough < max(self.MIN_MOVING_PACE, (1. - self.MAX_DIP_FRACTION) * restored)):
                continue
            before = np.median(raw[start - shoulder_samples:start])
            after = np.median(raw[stop:stop + shoulder_samples])
            if min(before, after) < self.MIN_SHOULDER_FRACTION * restored:
                continue
            low, high = np.interp(self.profile_times[[start, stop - 1]], self.times, arc)
            if self._straight(trace, arc, low - self.ARC_BEFORE, high + self.ARC_AFTER):
                self.profile_lift[start:stop] = np.clip(
                    lift[start:stop] - self.PACE_NOISE, 0., self.MAX_PACE_LIFT)

    def _neighborhoods(self, values, radius):
        padded = self.np.pad(values, radius, mode='edge')
        return self.np.lib.stride_tricks.sliding_window_view(padded, 2 * radius + 1)

    def _straight(self, trace, arc, start, stop):
        if not 0. <= start < stop <= arc[-1]:
            return False
        np = self.np
        distances = np.linspace(start, stop, 1 + math.ceil((stop - start) / self.CHORD_SPACING))
        points = np.column_stack([np.interp(distances, arc, axis) for axis in trace.T])
        chord = points[-1] - points[0]
        length = np.linalg.norm(chord)
        if length < self.MIN_CHORD_FRACTION * (stop - start):
            return False
        segments = np.diff(points, axis=0)
        # Check each direction so opposing bends cannot cancel one another.
        return bool(np.all(segments @ chord >
                           self.MIN_DIRECTION_COSINE * length * np.linalg.norm(segments, axis=1)))

    def sample(self, ticks):
        raw = super().sample(ticks)
        at = ticks / 90000.
        if not self.times[0] < at < self.times[-1]:
            return raw
        lift = self.np.interp(at, self.profile_times, self.profile_lift, left=0., right=0.)
        return min(100., raw + float(lift))
