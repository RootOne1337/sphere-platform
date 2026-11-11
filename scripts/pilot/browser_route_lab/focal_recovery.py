"""Image-only query calibration for replay experiments with fixed 3D maps."""

from dataclasses import dataclass

import cv2 as cv
import numpy as np

from motor_worker.route_localization import inlier_spatial_support

MIN_FIT = 16
MIN_HELD = 8
MIN_TOTAL = 24
FOCAL_BOUNDS = .80, 1.40


@dataclass(frozen=True)
class FocalEvidence:
    factor: float
    center: np.ndarray
    rotation: np.ndarray
    fit_inliers: int
    held_inliers: int
    held_error_px: float
    inliers: np.ndarray
    focal_sensitivity_px: float


def fit_partition(pixels):
    """Keep all observations in an 8 px tile on the same side of the split."""
    x, y = np.floor(pixels / 8).astype(np.int64).T
    return ((x * 73856093) ^ (y * 19349663) ^ ((x * y + y) * 83492791)) % 3 != 0


def query_calibration(base, factor):
    matrix = base.copy()
    matrix[0, 0] *= factor
    matrix[1, 1] *= factor
    return matrix


def _project_errors(world, pixels, rotation, translation, matrix):
    projected = cv.projectPoints(world, rotation, translation, matrix, None)[0].reshape(-1, 2)
    depth = (world @ cv.Rodrigues(rotation)[0].T + translation)[:, 2]
    residual = np.linalg.norm(projected - pixels, axis=1)
    return np.where((depth > 1e-5) & np.isfinite(residual), residual, np.inf)


def _optimize(world, pixels, start, base):
    from scipy.optimize import least_squares

    last = cached = None

    def evaluate(vector):
        nonlocal last, cached
        if last is not None and np.array_equal(last, vector):
            return cached
        matrix = query_calibration(base, np.exp(vector[6]))
        projected, jacobian = cv.projectPoints(world, vector[:3], vector[3:6], matrix, None)
        focal_column = jacobian[:, 6:8] @ np.array([matrix[0, 0], matrix[1, 1]])
        cached = (projected.reshape(-1) - pixels.reshape(-1),
                  np.column_stack((jacobian[:, :6], focal_column)))
        last = vector.copy()
        return cached

    low, high = np.log(FOCAL_BOUNDS)
    return least_squares(lambda v: evaluate(v)[0], start, jac=lambda v: evaluate(v)[1],
                         bounds=(np.r_[[-np.inf] * 6, low], np.r_[[np.inf] * 6, high]),
                         loss='soft_l1', f_scale=1.5, max_nfev=10,
                         ftol=2e-4, xtol=2e-4, gtol=2e-4, x_scale='jac').x


def _focal_sensitivity(world, rotation, translation, matrix):
    _, jacobian = cv.projectPoints(world, rotation, translation, matrix, None)
    focal_column = jacobian[:, 6:8] @ np.array([matrix[0, 0], matrix[1, 1]])
    pose_columns = jacobian[:, :6]
    compensated = pose_columns @ np.linalg.lstsq(pose_columns, focal_column, rcond=None)[0]
    return float(np.linalg.norm(focal_column - compensated) / np.sqrt(len(world)))


def _score(world, pixels, fit, vector, base):
    if not np.isfinite(vector).all():
        return None
    rotation, translation, factor = vector[:3], vector[3:6], float(np.exp(vector[6]))
    matrix = query_calibration(base, factor)
    errors = _project_errors(world, pixels, rotation, translation, matrix)
    inliers = errors <= 3.
    fitted, held = inliers & fit, inliers & ~fit
    nfit, nheld = int(fitted.sum()), int(held.sum())
    if (nfit < MIN_FIT or nheld < MIN_HELD or nfit + nheld < MIN_TOTAL
            or nheld * 2 < (~fit).sum() or inliers.mean() < .5
            or len(np.unique(np.floor(pixels[held] / 32), axis=0)) < 5
            or not inlier_spatial_support(pixels[inliers]) or np.median(errors[inliers]) > 2.):
        return None
    fit_world = world[fitted]
    singular = np.linalg.svd(fit_world - fit_world.mean(axis=0), compute_uv=False)
    if singular[0] <= 0 or singular[2] / singular[0] < 1e-4:
        return None
    axes = cv.Rodrigues(rotation)[0]
    return FocalEvidence(factor, -axes.T @ translation, axes, nfit, nheld,
                         float(np.minimum(errors[~fit], 8.).mean()), inliers,
                         _focal_sensitivity(fit_world, rotation, translation, matrix))


def score_fixed_query(world, pixels, fit, center, rotation, base):
    """Score a pose fitted only to the selected pixels, with nominal intrinsics."""
    rvec = cv.Rodrigues(rotation)[0].reshape(3)
    return _score(world, pixels, fit, np.r_[rvec, -rotation @ center, 0.], base)


def prefer_adaptive(adaptive, nominal):
    """Require an improvement on withheld pixels when nominal also qualifies."""
    return adaptive is not None and (
        nominal is None or adaptive.held_inliers >= nominal.held_inliers + 2
        or (adaptive.held_inliers >= nominal.held_inliers
            and adaptive.held_error_px <= nominal.held_error_px - .2))


def fit_query_focal(world, pixels, base):
    """Fit one correspondence batch and score pose/focal on disjoint image tiles.

    This proposal carries no navigation authority. A caller must still compare
    competing places and nominal calibration and verify on a later current image.
    """
    world, pixels, base = (np.asarray(array, np.float64) for array in (world, pixels, base))
    if (world.ndim != 2 or world.shape[1:] != (3,) or not 28 <= len(world) <= 4096
            or pixels.shape != (len(world), 2) or base.shape != (3, 3)
            or not all(np.isfinite(array).all() for array in (world, pixels, base))
            or np.any(np.diag(base)[:2] <= 0) or not np.array_equal(base[2], (0., 0., 1.))
            or np.any(np.abs(pixels) > 8192)):
        return None
    fit = fit_partition(pixels)
    if fit.sum() < MIN_FIT or (~fit).sum() < MIN_HELD:
        return None
    train_world, train_pixels = world[fit], pixels[fit]
    low, high = FOCAL_BOUNDS
    for factor in (1., np.sqrt(high), np.sqrt(low)):
        matrix = query_calibration(base, factor)
        ok, rotation, translation, inliers = cv.solvePnPRansac(
            train_world, train_pixels, matrix, None, iterationsCount=180,
            reprojectionError=5., confidence=.999, flags=cv.SOLVEPNP_AP3P)
        if not ok or inliers is None or len(inliers) < MIN_FIT:
            continue
        index = inliers[:, 0]
        start = np.r_[rotation[:, 0], translation[:, 0], np.log(factor)]
        vector = _optimize(train_world[index], train_pixels[index], start, base)
        matrix = query_calibration(base, np.exp(vector[6]))
        supported = _project_errors(train_world, train_pixels, vector[:3], vector[3:6], matrix) <= 4.
        if supported.sum() < MIN_FIT:
            continue
        vector = _optimize(train_world[supported], train_pixels[supported], vector, base)
        if low + .015 < np.exp(vector[6]) < high - .015:
            proposal = _score(world, pixels, fit, vector, base)
            if proposal is not None and proposal.focal_sensitivity_px >= 4.:
                return proposal
    return None
