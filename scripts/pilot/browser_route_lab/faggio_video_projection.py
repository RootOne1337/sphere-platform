"""Project a diagnostic world-space route into the recorded Faggio viewport."""

from dataclasses import dataclass

import cv2 as cv
import numpy as np

from scripts.pilot.browser_route_lab.follow_world import render_camera_for_frame


@dataclass(frozen=True)
class Camera:
    position: np.ndarray
    quaternion: np.ndarray
    projection: np.ndarray


def _camera(row):
    if not row.get('renderCameraForFrame'):
        return None
    render = render_camera_for_frame(
        row.get('renderCameraForFrame'), sequence=row['sequence'],
        timestamp_us=row.get('timing', {}).get('frameTimestampUs'), browser_ms=row['sourceBrowserMs'],
    )
    if render is None:
        return None
    quaternion = np.asarray(render['quaternion'], dtype=float)
    norm = np.linalg.norm(quaternion)
    projection = np.asarray(render['projection'], dtype=float)
    if not .999 <= norm <= 1.001 or (projection[:2] <= 0).any():
        return None
    return Camera(np.asarray(render['position'], dtype=float), quaternion / norm, projection)


def _interpolate_quaternion(first, last, fraction):
    dot = np.dot(first, last)
    if dot < 0:
        last, dot = -last, -dot
    if dot > .9995:
        quaternion = (1 - fraction) * first + fraction * last
        return quaternion / np.linalg.norm(quaternion)
    angle = np.arccos(dot)
    return (np.sin((1 - fraction) * angle) * first + np.sin(fraction * angle) * last) / np.sin(angle)


def _camera_to_world(quaternion):
    x, y, z, w = quaternion
    return np.array([
        [1 - 2 * (y*y + z*z), 2 * (x*y - z*w), 2 * (x*z + y*w)],
        [2 * (x*y + z*w), 1 - 2 * (x*x + z*z), 2 * (y*z - x*w)],
        [2 * (x*z - y*w), 2 * (y*z + x*w), 1 - 2 * (x*x + y*y)],
    ])


class ReportCameraTrack:
    """Use source-bound Three.js camera samples and interpolate nearby samples in time."""

    def __init__(self, rows, capture, *, max_gap_ms=250.):
        self.times = np.asarray([row['sourceBrowserMs'] for row in rows], dtype=float)
        if (not np.isfinite(self.times).all() or np.any(np.diff(self.times) <= 0)
                or not np.isfinite(max_gap_ms) or max_gap_ms <= 0):
            raise ValueError('Invalid report camera timeline')
        self.cameras = [_camera(row) for row in rows]
        self.max_gap_ms = max_gap_ms
        self.source_size = np.array([capture['sourceWidth'], capture['sourceHeight']], dtype=float)
        self.output_size = np.array([capture['width'], capture['height']], dtype=float)
        if (not np.isfinite([self.source_size, self.output_size]).all()
                or (self.source_size <= 0).any() or (self.output_size <= 0).any()):
            raise ValueError('Invalid report viewport geometry')
        framing = capture.get('canvasFraming')
        scale = self.output_size / self.source_size
        if framing == 'fit':
            self.scale = scale.min()
        elif framing is None or framing == 'full' and np.array_equal(self.source_size, self.output_size):
            self.scale = scale.max()
        else:
            raise ValueError('Unknown or inconsistent report viewport framing')
        self.offset = (self.output_size - self.source_size * self.scale) / 2

    def sample(self, browser_ms):
        """Return a camera only for an exact observer time or within a short valid bracket."""
        if not np.isfinite(browser_ms):
            return None
        index = np.searchsorted(self.times, browser_ms)
        if index < len(self.times) and self.times[index] == browser_ms:
            return self.cameras[index]
        if index == 0 or index == len(self.times):
            return None
        first, last = self.cameras[index - 1:index + 1]
        gap = self.times[index] - self.times[index - 1]
        if first is None or last is None or gap > self.max_gap_ms:
            return None
        fraction = (browser_ms - self.times[index - 1]) / gap
        return Camera((1 - fraction) * first.position + fraction * last.position,
                      _interpolate_quaternion(first.quaternion, last.quaternion, fraction),
                      (1 - fraction) * first.projection + fraction * last.projection)

    def project(self, browser_ms, world_points):
        """Project GTA coordinates [x, y, elevation] in their original path order."""
        camera = self.sample(browser_ms)
        points = np.asarray(world_points, dtype=float).reshape(-1, 3)
        if camera is None or not len(points):
            return np.empty((0, 2))
        # Three uses X right, Y up and Z opposite the GTA horizontal Y coordinate.
        world = points[:, [0, 2, 1]] * [1., 1., -1.]
        local = (world - camera.position) @ _camera_to_world(camera.quaternion)
        depth = -local[:, 2]
        front = np.isfinite(local).all(axis=1) & (depth > 1e-4)
        ndc = np.full((len(points), 2), np.nan)
        np.divide(local[:, :2], depth[:, None], out=ndc, where=front[:, None])
        ndc = ndc * camera.projection[:2] - camera.projection[2:]
        source = (ndc * [1, -1] + 1) * self.source_size / 2
        pixels = source * self.scale + self.offset
        visible = (front & (source >= 0).all(axis=1) & (source < self.source_size).all(axis=1)
                   & (pixels >= 0).all(axis=1) & (pixels < self.output_size).all(axis=1))
        return _first_visible_run(pixels, visible)


def _first_visible_run(points, visible):
    first = np.flatnonzero(visible)
    if not len(first):
        return points[:0]
    start = first[0]
    after = np.flatnonzero(~visible[start:])
    return points[start:start + after[0]] if len(after) else points[start:]


def _in_view(points, size):
    return np.isfinite(points).all(axis=1) & (points >= 0).all(axis=1) & (points < size).all(axis=1)


def track_report_points(reference, current, pixels):
    """Transfer visible landmark pixels between nearby gray frames for display."""
    points = np.asarray(pixels, dtype=np.float32).reshape(-1, 2)
    empty = points[:0]
    if reference is None or current is None or reference.ndim != 2 or reference.shape != current.shape:
        return empty
    size = current.shape[::-1]
    points = points[_in_view(points, size)]
    if reference is current:
        return points
    minimum = max(8, np.ceil(.45 * len(points)))
    if len(points) < minimum:
        return empty

    settings = dict(winSize=(17, 17), maxLevel=2)
    tracked, status, error = cv.calcOpticalFlowPyrLK(reference, current, points[:, None], None, **settings)
    if tracked is None or status is None or error is None:
        return empty
    tracked = tracked[:, 0]
    good = ((status.ravel() == 1) & _in_view(tracked, size) & (error.ravel() <= 24)
            & (np.linalg.norm(tracked - points, axis=1) <= 32))
    first, last = points[good], tracked[good]
    if len(last) < minimum:
        return empty

    returned, status, _ = cv.calcOpticalFlowPyrLK(current, reference, last[:, None], None, **settings)
    if returned is None or status is None:
        return empty
    good = (status.ravel() == 1) & (np.linalg.norm(returned[:, 0] - first, axis=1) <= 1)
    return last[good] if np.count_nonzero(good) >= minimum else empty
