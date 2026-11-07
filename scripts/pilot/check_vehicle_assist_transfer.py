"""Bounded image measurements for the isolated vehicle assist replay."""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence

from motor_worker.route_reference_lk import MAX_PER_VIEW, SIZE
from scripts.pilot.check_vehicle_measured_provider import Anchor, Frame, Measurements
from scripts.pilot.route_mask_raster import reconstruction_mask
from scripts.pilot.route_masks import VEHICLE_MIRROR, WATERMARK, _precise_hud

MAX_EDGE_SECONDS = .120
MAX_TRANSFER_SECONDS = .250
MAX_EDGES = 8
MIN_PAIRS = 24
_METHODS = frozenset({'dis_raw', 'dis_hp', 'lk_raw', 'lk_hp'})
_DIS_SIZE = (480, 270)
_HEX = frozenset('0123456789abcdef')


class AssistTransfer:
    """One worker's image-only transfer from a caller-verified stock anchor.

    The caller binds frames to one capture and supplies the actual observation
    clock (source PTS in replay). This helper cannot certify anchor provenance.
    It never resects a pose, advances the anchor, or authorizes vehicle plans.
    """

    def __init__(self, bank, *, query_mask=None):
        import cv2 as cv
        import numpy as np

        self.cv, self.np = cv, np
        route_mask = self._mask(bank['mask'])
        if query_mask is None:
            rectangles = tuple(dict.fromkeys((*_precise_hud(), VEHICLE_MIRROR, WATERMARK)))
            query_mask = reconstruction_mask(rectangles, SIZE)
        self.mask = cv.bitwise_and(route_mask, self._mask(query_mask))
        self.dis_safe = self._erode(self.mask, 13)
        self.lk_safe = self._erode(self.mask, 17)
        self.native_ids = np.asarray(bank['native_ids'])
        if self.native_ids.ndim != 1 or self.native_ids.dtype.kind not in 'iu':
            raise ValueError('vehicle_assist_transfer_native_ids')
        self.dis = None

    def _mask(self, value):
        np = self.np
        mask = np.asarray(value)
        if mask.shape != SIZE[::-1] or mask.dtype != np.uint8 or not np.all((mask == 0) | (mask == 255)):
            raise ValueError('vehicle_assist_transfer_mask')
        return mask

    def _erode(self, mask, radius):
        cv, np = self.cv, self.np
        kernel = np.ones((2 * radius + 1,) * 2, np.uint8)
        return cv.erode(mask, kernel, borderType=cv.BORDER_CONSTANT, borderValue=0)

    def _allowed(self, pixels, safe):
        np = self.np
        okay = np.isfinite(pixels).all(axis=1) & (pixels >= 0).all(axis=1) & (pixels < SIZE).all(axis=1)
        indices = np.minimum(np.rint(pixels[okay]).astype(int), np.asarray(SIZE) - 1)
        okay[okay] = safe[indices[:, 1], indices[:, 0]] == 255
        return okay

    def _valid_frame(self, frame):
        np = self.np
        return (type(frame) is Frame and type(frame.receiver_sequence) is int and frame.receiver_sequence >= 1
                and type(frame.received_at) in (int, float) and math.isfinite(frame.received_at)
                and type(frame.rgb_sha256) is str and len(frame.rgb_sha256) == 64
                and all(c in _HEX for c in frame.rgb_sha256)
                and isinstance(frame.gray, np.ndarray) and frame.gray.dtype == np.uint8
                and frame.gray.shape == SIZE[::-1])

    def _ordered_path(self, frames, source):
        if (not isinstance(frames, Sequence) or not 2 <= len(frames) <= MAX_EDGES + 1
                or type(source) is not Anchor or type(source.inliers) is not Measurements
                or not self._valid_frame(source.frame) or not all(self._valid_frame(frame) for frame in frames)):
            return False
        first = frames[0]
        if first is not source.frame and (first.receiver_sequence != source.frame.receiver_sequence
                or first.received_at != source.frame.received_at or first.rgb_sha256 != source.frame.rgb_sha256
                or not self.np.array_equal(first.gray, source.frame.gray)):
            return False
        if (len({frame.rgb_sha256 for frame in frames}) != len(frames)
                or frames[-1].received_at - first.received_at > MAX_TRANSFER_SECONDS + 1e-9):
            return False
        return all(b.receiver_sequence > a.receiver_sequence
                   and 0 < b.received_at - a.received_at <= MAX_EDGE_SECONDS + 1e-9
                   for a, b in zip(frames, frames[1:]))

    def _unambiguous(self, pixels):
        rounded = [tuple(pixel) for pixel in self.np.rint(pixels).astype(int)]
        occupancy = Counter(rounded)
        return self.np.array([occupancy[p] == 1 for p in rounded], dtype=bool)

    def _image(self, gray, highpass):
        if not highpass:
            return gray
        cv, np = self.cv, self.np
        f = gray.astype(np.float32)
        detail = f - cv.GaussianBlur(f, (13, 13), 2.)
        return np.uint8(np.clip(128 + 3 * detail, 0, 255))

    def _dense_pair(self, first, current, pixels):
        cv, np = self.cv, self.np
        if self.dis is None:
            self.dis = cv.DISOpticalFlow_create(cv.DISOPTICAL_FLOW_PRESET_FAST)
            self.dis.setFinestScale(1)
            self.dis.setGradientDescentIterations(16)
            self.dis.setVariationalRefinementIterations(3)
        a, b = (cv.resize(image, _DIS_SIZE, interpolation=cv.INTER_AREA) for image in (first, current))
        forward = self.dis.calc(a, b, None)
        backward = self.dis.calc(b, a, None)

        def displacement(flow, uv):
            q = ((uv + .5) / 2 - .5).astype(np.float32)
            return 2 * cv.remap(flow, q[:, 0, None], q[:, 1, None], cv.INTER_LINEAR,
                                borderMode=cv.BORDER_REPLICATE).reshape(-1, 2)

        target = pixels + displacement(forward, pixels)
        finite = np.isfinite(target).all(axis=1)
        # A nonfinite forward flow is never sampled by the backward check.
        valid_target = target[finite]
        back = valid_target + displacement(backward, valid_target) if len(valid_target) else valid_target
        finite[finite] = np.linalg.norm(back - pixels[finite], axis=1) <= 1.5
        return target, finite

    def _lk_pair(self, first, current, pixels):
        cv, np = self.cv, self.np
        opts = dict(winSize=(21, 21), maxLevel=3,
                    criteria=(cv.TERM_CRITERIA_EPS | cv.TERM_CRITERIA_COUNT, 30, .01))
        uv = pixels.reshape(-1, 1, 2)
        target, status, error = cv.calcOpticalFlowPyrLK(first, current, uv, None, **opts)
        if target is None or status is None or error is None:
            return None, None
        target = target.reshape(-1, 2)
        forward = ((status.ravel() == 1) & np.isfinite(error.ravel()) & (error.ravel() <= 12)
                   & np.isfinite(target).all(axis=1))
        if forward.any():
            back, status, _ = cv.calcOpticalFlowPyrLK(current, first, target[forward], None, **opts)
            if back is None or status is None:
                return None, None
            forward[forward] = ((status.ravel() == 1)
                                & (np.linalg.norm(back.reshape(-1, 2) - pixels[forward], axis=1) <= 1))
        return target, forward

    def transfer(self, frames, source, *, method='dis_raw', min_rows=MIN_PAIRS):
        """Return newest-frame measurements, optionally as a partial fusion input."""
        np = self.np
        if type(method) is not str or method not in _METHODS:
            raise ValueError('vehicle_assist_transfer_method')
        if type(min_rows) is not int or not 8 <= min_rows <= MIN_PAIRS:
            raise ValueError('vehicle_assist_transfer_min_rows')
        if not self._ordered_path(frames, source):
            return None
        rows = np.asarray(source.inliers.rows)
        pixels = np.asarray(source.inliers.pixels)
        if (rows.ndim != 1 or rows.dtype.kind not in 'iu' or not min_rows <= len(rows) <= MAX_PER_VIEW
                or pixels.shape != (len(rows), 2) or pixels.dtype.kind not in 'fiu'
                or (rows < 0).any() or (rows >= len(self.native_ids)).any()):
            return None
        ids = self.native_ids[rows]
        if (ids <= 0).any() or len(np.unique(ids)) != len(rows):
            return None

        dense = method.startswith('dis_')
        safe = self.dis_safe if dense else self.lk_safe
        pair = self._dense_pair if dense else self._lk_pair
        highpass = method.endswith('_hp')
        keep = self._allowed(pixels, safe)
        rows, pixels = rows[keep], pixels[keep].astype(np.float32)
        keep = self._unambiguous(pixels)
        rows, pixels = rows[keep], pixels[keep]
        first = self._image(frames[0].gray, highpass)
        for frame in frames[1:]:
            if len(rows) < min_rows:
                return None
            current = self._image(frame.gray, highpass)
            target, keep = pair(first, current, pixels)
            if target is None:
                return None
            keep &= self._allowed(target, safe)
            rows, pixels = rows[keep], target[keep]
            keep = self._unambiguous(pixels)
            rows, pixels = rows[keep], pixels[keep]
            first = current
        if len(rows) < min_rows:
            return None
        rows.setflags(write=False)
        pixels.setflags(write=False)
        return Measurements(rows, pixels, 'propagated')
