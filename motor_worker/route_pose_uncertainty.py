"""Local PnP sensitivity; never a pose, map, motion or execution permit.

The covariance is conditional on fixed correct 3D landmarks, correspondences and
an independent isotropic pixel-noise model. It is not a calibrated confidence
interval. The separate pixel bound permits fully correlated errors, but is a
first-order bound only for the caller's stated per-coordinate error bound. Map
bias, wrong matches, occlusion, another PnP solution and nonlinear error remain
outside both models. Unusable estimates must not waive another admission gate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real


@dataclass(frozen=True)
class PoseUncertainty:
    usable: bool
    reason: str
    inliers: int = 0
    rank: int = 0
    condition: float | None = None
    depth_scale_units: float | None = None
    noise_sigma_px: float | None = None
    center_std_units: float | None = None
    center_3sigma_units: float | None = None
    rotation_std_rad: float | None = None
    rotation_3sigma_rad: float | None = None
    center_pixel_bound_units: float | None = None
    rotation_pixel_bound_rad: float | None = None
    maximum_center_bound_units: float | None = None
    covariance: tuple[tuple[float, ...], ...] | None = None
    linearized_only: bool = True


def _dimensionless_jacobian(camera_points, rotation, intrinsics, depth_scale):
    """Derivative for [left camera rotation, world camera centre / L]."""
    import numpy as np

    n = len(camera_points)
    x, y, z = camera_points.T
    projection = np.zeros((n, 2, 3), np.float64)
    projection[:, 0, 0] = intrinsics[0, 0] / z
    projection[:, 0, 2] = -intrinsics[0, 0] * x / z**2
    projection[:, 1, 1] = intrinsics[1, 1] / z
    projection[:, 1, 2] = -intrinsics[1, 1] * y / z**2
    negative_skew = np.zeros((n, 3, 3), np.float64)
    negative_skew[:, 0, 1], negative_skew[:, 0, 2] = z, -y
    negative_skew[:, 1, 0], negative_skew[:, 1, 2] = -z, x
    negative_skew[:, 2, 0], negative_skew[:, 2, 1] = y, -x
    return np.concatenate(
        (projection @ negative_skew, projection @ (-depth_scale * rotation)), axis=2
    ).reshape(2 * n, 6)


def estimate_pose_uncertainty(
    camera_points,
    world_to_camera_rotation,
    intrinsics,
    residuals_px,
    median_moving_step_units,
    *,
    pixel_error_bound_px=0.5,
    max_step_fraction=0.01,
    maximum_condition=1e6,
):
    """Measure sensitivity of an already verified fixed-intrinsics inlier pose.

    ``camera_points = R @ (world_point - camera_center)`` and ``residuals_px``
    are N x 3 and N x 2 in the same integer-centre pixel convention as K.
    Covariance order is [camera-frame infinitesimal rotation, world centre].
    A moving-step median must be supplied by a separately validated trajectory;
    this function does not invent a stationary threshold or infer map scale.

    L = median depth makes J = Dpi [-skew(Xc), -L R] dimensionless. An SVD
    computes the weighted inverse without forming normal equations. The scalar
    noise is max(component MAD / Phi^-1(.75), b / sqrt(3)); the second term is
    the standard deviation of uniform quantization on [-b, b]. Huber weights
    suppress large centred residuals. This is a conditional noise model only.

    For P = (sqrt(W) J)^+ sqrt(W), each 3-row block B obeys
    ||B e||2 <= b min(sum_j ||B[:,j]||2, sqrt(2N) ||B||2) when ||e||inf <= b.
    This bound allows shared pixel errors and does not shrink just because the
    same data are repeated. Both terms are invariant to rotating world axes;
    centre uncertainty scales with world units. The centre bound must fit the
    specified fraction of moving step; it is never clipped to that fraction.
    """
    import numpy as np

    scalar_inputs = (median_moving_step_units, pixel_error_bound_px,
                     max_step_fraction, maximum_condition)
    if any(isinstance(value, (bool, np.bool_)) or not isinstance(value, Real)
           for value in scalar_inputs):
        return PoseUncertainty(False, "invalid_scalar_type")
    try:
        points = np.asarray(camera_points, np.float64)
        rotation = np.asarray(world_to_camera_rotation, np.float64)
        calibration = np.asarray(intrinsics, np.float64)
        residual = np.asarray(residuals_px, np.float64)
        step, bound, fraction, condition_limit = map(
            float,
            scalar_inputs,
        )
    except (TypeError, ValueError, OverflowError):
        return PoseUncertainty(False, "invalid_input")
    n = len(points) if points.ndim else 0
    if (points.ndim != 2 or points.shape[1:] != (3,) or not 20 <= n <= 8192
            or residual.shape != (n, 2) or rotation.shape != (3, 3)
            or calibration.shape != (3, 3)):
        return PoseUncertainty(False, "invalid_shape_or_count", inliers=n)
    if (not all(np.isfinite(a).all() for a in (points, rotation, calibration, residual))
            or not all(math.isfinite(x) for x in (step, bound, fraction, condition_limit))
            or min(step, bound, fraction) <= 0 or fraction > 0.05 or condition_limit < 1):
        return PoseUncertainty(False, "invalid_finite_input_or_policy", inliers=n)
    if (not np.allclose(rotation.T @ rotation, np.eye(3), rtol=0, atol=1e-6)
            or abs(float(np.linalg.det(rotation)) - 1) > 1e-6
            or calibration[0, 0] <= 0 or calibration[1, 1] <= 0
            or not np.allclose(calibration[2], [0, 0, 1], rtol=0, atol=1e-12)
            or abs(calibration[0, 1]) > 1e-12 or abs(calibration[1, 0]) > 1e-12):
        return PoseUncertainty(False, "invalid_rotation_or_pinhole_intrinsics", inliers=n)
    if (points[:, 2] <= 0).any():
        return PoseUncertainty(False, "nonpositive_depth", inliers=n)
    scale = float(np.median(points[:, 2]))
    cap = step * fraction
    if not math.isfinite(cap) or cap <= 0:
        return PoseUncertainty(False, "invalid_step_cap", inliers=n)
    try:
        geometry_singular = np.linalg.svd(
            (points - np.mean(points, axis=0)) / scale, compute_uv=False
        )
        if geometry_singular[0] <= 0 or geometry_singular[1] / geometry_singular[0] < 1e-4:
            return PoseUncertainty(False, "near_collinear_geometry", inliers=n)
        centered_residual = residual - np.median(residual, axis=0)
        sigma = max(bound / math.sqrt(3), float(np.median(np.abs(centered_residual)))
                    / 0.6744897501960817)
        magnitude = np.linalg.norm(centered_residual, axis=1)
        weight = np.ones(n, np.float64)
        np.divide(1.345 * sigma, magnitude, out=weight, where=magnitude > 1.345 * sigma)
        sqrt_weight = np.repeat(np.sqrt(weight), 2)
        jacobian = _dimensionless_jacobian(points, rotation, calibration, scale)
        weighted = jacobian * sqrt_weight[:, None]
        u, singular, vt = np.linalg.svd(weighted, full_matrices=False)
        threshold = singular[0] * max(weighted.shape) * np.finfo(np.float64).eps
        rank = int((singular > threshold).sum())
        condition = float(singular[0] / singular[-1]) if singular[-1] > 0 else math.inf
        if rank < 6 or not math.isfinite(condition) or condition > condition_limit:
            return PoseUncertainty(False, "rank_deficient_or_ill_conditioned", inliers=n,
                                   rank=rank, condition=condition, depth_scale_units=scale)
        inverse = (vt.T / singular) @ u.T
        sensitivity = inverse * sqrt_weight[None, :]
        covariance = sigma**2 * ((vt.T / singular**2) @ vt)
        conversion = np.array([1., 1., 1., scale, scale, scale])
        covariance *= conversion[:, None] * conversion[None, :]

        def block_bound(block):
            triangle = float(np.linalg.norm(block, axis=0).sum())
            spectral = math.sqrt(2 * n) * float(np.linalg.norm(block, ord=2))
            return bound * min(triangle, spectral)

        rotation_bound = block_bound(sensitivity[:3])
        center_bound = scale * block_bound(sensitivity[3:])
        rotation_std = math.sqrt(max(0., float(np.linalg.eigvalsh(covariance[:3, :3])[-1])))
        center_std = math.sqrt(max(0., float(np.linalg.eigvalsh(covariance[3:, 3:])[-1])))
    except (np.linalg.LinAlgError, FloatingPointError, OverflowError, ZeroDivisionError):
        return PoseUncertainty(False, "numerical_failure", inliers=n)
    if not np.isfinite(covariance).all() or not all(math.isfinite(v) for v in (
            scale, sigma, rotation_bound, center_bound, rotation_std, center_std)):
        return PoseUncertainty(False, "nonfinite_estimate", inliers=n)
    usable = center_bound <= cap
    return PoseUncertainty(
        usable, "linearized_sensitivity_available" if usable else "pixel_bound_exceeds_step_cap",
        inliers=n, rank=rank, condition=condition, depth_scale_units=scale,
        noise_sigma_px=sigma, center_std_units=center_std, center_3sigma_units=3 * center_std,
        rotation_std_rad=rotation_std, rotation_3sigma_rad=3 * rotation_std,
        center_pixel_bound_units=center_bound, rotation_pixel_bound_rad=rotation_bound,
        maximum_center_bound_units=cap,
        covariance=tuple(tuple(map(float, row)) for row in covariance),
    )
