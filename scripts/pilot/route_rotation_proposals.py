"""Bounded offline rotation proposals for measured route localization.

Scores select a reference and an initial view transform. Callers still have
to measure current-image pixels and verify a pose against the sealed map.
"""

import cv2 as cv
import numpy as np


THUMBNAIL_SIZE = (96, 54)
ANGLE_GRID = tuple((yaw, pitch) for yaw in range(-64, 65, 8) for pitch in range(-32, 33, 8))
REFINEMENT = tuple((yaw, pitch) for yaw in (-4, 0, 4) for pitch in (-4, 0, 4))


def view_rotation(yaw, pitch):
    """Rotate source-camera rays into the candidate camera frame."""
    horizontal = cv.Rodrigues(np.radians([0., yaw, 0.]))[0]
    vertical = cv.Rodrigues(np.radians([pitch, 0., 0.]))[0]
    return horizontal @ vertical


class RotationProposalBank:
    def __init__(self, views, source_mask, query_mask, intrinsics, *, angles=ANGLE_GRID):
        shape = THUMBNAIL_SIZE[::-1]
        k = np.asarray(intrinsics, dtype=np.float64)
        if (not 1 <= len(views) <= 8 or not 1 <= len(angles) <= 250
                or any(view.shape != shape or view.dtype != np.uint8 for view in views.values())
                or source_mask.shape != shape or source_mask.dtype != np.uint8
                or query_mask.shape != shape or query_mask.dtype != np.bool_
                or k.shape != (3, 3) or not np.isfinite(k).all()
                or min(k[0, 0], k[1, 1]) <= 0 or not np.allclose(k[2], (0, 0, 1))
                or any(not np.isfinite((yaw, pitch)).all() or abs(yaw) > 105 or abs(pitch) > 40
                       for yaw, pitch in angles)):
            raise ValueError('route_rotation_proposal_inputs')
        self.views = {index: image.copy() for index, image in views.items()}
        self.k = k.copy()
        self.k_inv = np.linalg.inv(k)
        self.source_mask = source_mask.copy()
        self.query_mask = query_mask.copy()
        priors, masks, features = [], [], []
        for view in views:
            for yaw, pitch in angles:
                appearance = self._appearance(view, yaw, pitch)
                if appearance is not None:
                    mask, normalized = appearance
                    priors.append((view, yaw, pitch))
                    masks.append(mask.astype(np.float32).ravel())
                    features.append(normalized.ravel())
        self.priors = tuple(priors)
        self.masks = np.asarray(masks, np.float32).reshape(-1, shape[0] * shape[1])
        self.features = np.asarray(features, np.float32).reshape(self.masks.shape)
        self.mask_count = self.masks.sum(axis=1)

    def _appearance(self, view, yaw, pitch):
        homography = self.k @ view_rotation(yaw, pitch) @ self.k_inv
        mask = cv.warpPerspective(self.source_mask, homography, THUMBNAIL_SIZE,
                                  flags=cv.INTER_NEAREST) > 250
        mask &= self.query_mask
        if mask.sum() < 420:
            return None
        pixels = cv.warpPerspective(self.views[view], homography, THUMBNAIL_SIZE).astype(np.float32)
        pixels = (pixels - pixels[mask].mean()) * mask
        length = np.linalg.norm(pixels)
        return (mask, pixels / length) if length > 1e-3 else None

    def rank(self, image):
        if image.shape != THUMBNAIL_SIZE[::-1] or image.dtype != np.uint8:
            raise ValueError('route_rotation_proposal_query')
        query = image.astype(np.float32).ravel()
        query_sum = self.masks @ query
        energy = self.masks @ (query * query) - query_sum ** 2 / self.mask_count
        scores = self.features @ query / np.sqrt(np.maximum(energy, 1e-6))
        distinct = []
        for row in np.argsort(-scores, kind='stable'):
            view, yaw, pitch = self.priors[row]
            if energy[row] <= 1e-6 or any(abs(yaw - other_yaw) <= 8 and abs(pitch - other_pitch) <= 8
                                        for _, other_yaw, other_pitch in distinct):
                continue
            distinct.append((view, yaw, pitch))
            if len(distinct) == 3:
                break
        refined = []
        for view, yaw, pitch in distinct:
            trials = []
            for yaw_delta, pitch_delta in REFINEMENT:
                y, p = yaw + yaw_delta, pitch + pitch_delta
                appearance = self._appearance(view, y, p)
                if appearance is None:
                    continue
                mask, reference = appearance
                pixels = image[mask].astype(np.float32)
                length = np.linalg.norm(pixels - pixels.mean())
                if length > 1e-3:
                    trials.append((float(reference[mask] @ pixels / length), view, y, p))
            if trials:
                refined.append(max(trials))
        return sorted(refined, reverse=True)
