"""Synthetic mathematical checks only; no inference or dataset admission."""

import math

import numpy as np
import pytest

from motor_worker.route_pose_uncertainty import (
    _dimensionless_jacobian,
    estimate_pose_uncertainty,
)


def cloud(n=128):
    rng = np.random.default_rng(41)
    points = rng.uniform([-4, -3, 8], [4, 3, 25], (n, 3))
    rotation = np.array([[0.8, 0., 0.6], [0., 1., 0.], [-0.6, 0., 0.8]])
    calibration = np.array([[800., 0., 480.], [0., 810., 270.], [0., 0., 1.]])
    residual = rng.normal(0, .1, (n, 2))
    return points, rotation, calibration, residual


def test_sensitivity_and_conditional_covariance_are_separate():
    result = estimate_pose_uncertainty(*cloud(), 100.)
    assert result.usable and result.rank == 6 and result.linearized_only
    assert result.noise_sigma_px == pytest.approx(.5 / math.sqrt(3))
    assert result.center_pixel_bound_units > result.center_3sigma_units
    assert result.center_3sigma_units == pytest.approx(3 * result.center_std_units)
    assert result.rotation_3sigma_rad == pytest.approx(3 * result.rotation_std_rad)
    cov = np.asarray(result.covariance)
    np.testing.assert_allclose(cov, cov.T, atol=1e-18)
    assert np.linalg.eigvalsh(cov).min() > 0


def test_unsafe_bound_is_reported_never_clipped():
    result = estimate_pose_uncertainty(*cloud(), .45684749)
    assert not result.usable and result.reason == "pixel_bound_exceeds_step_cap"
    assert result.maximum_center_bound_units == pytest.approx(.0045684749)
    assert result.center_pixel_bound_units > result.maximum_center_bound_units
    assert result.covariance is not None


def test_sim3_equivariance_including_rotated_world_axes():
    points, rotation, calibration, residual = cloud()
    original = estimate_pose_uncertainty(points, rotation, calibration, residual, 100.)
    q = np.array([[0., -1., 0.], [0.6, 0., -0.8], [0.8, 0., 0.6]])
    scale = 3.7
    changed = estimate_pose_uncertainty(scale * points, rotation @ q.T,
                                        calibration, residual, scale * 100.)
    transform = np.zeros((6, 6))
    transform[:3, :3], transform[3:, 3:] = np.eye(3), scale * q
    np.testing.assert_allclose(changed.covariance,
                               transform @ np.asarray(original.covariance) @ transform.T,
                               rtol=1e-11, atol=1e-16)
    assert changed.condition == pytest.approx(original.condition, rel=1e-12)
    assert changed.center_pixel_bound_units == pytest.approx(
        scale * original.center_pixel_bound_units, rel=1e-12)
    assert changed.rotation_pixel_bound_rad == pytest.approx(
        original.rotation_pixel_bound_rad, rel=1e-12)
    assert changed.usable == original.usable


def test_repeating_data_does_not_reduce_correlated_pixel_bound():
    points, rotation, calibration, _ = cloud()
    residual = np.zeros((len(points), 2))
    original = estimate_pose_uncertainty(points, rotation, calibration, residual, 100.)
    repeated = estimate_pose_uncertainty(np.tile(points, (4, 1)), rotation, calibration,
                                         np.tile(residual, (4, 1)), 100.)
    assert repeated.center_std_units == pytest.approx(original.center_std_units / 2)
    assert repeated.center_pixel_bound_units == pytest.approx(original.center_pixel_bound_units)
    assert repeated.rotation_pixel_bound_rad == pytest.approx(original.rotation_pixel_bound_rad)


def test_bound_covers_fully_shared_pixel_bias_in_linear_model():
    points, rotation, calibration, _ = cloud()
    result = estimate_pose_uncertainty(points, rotation, calibration,
                                       np.zeros((len(points), 2)), 100.)
    jacobian = _dimensionless_jacobian(points, rotation, calibration,
                                      result.depth_scale_units)
    shift = np.linalg.pinv(jacobian) @ np.tile([.5, -.5], len(points))
    assert np.linalg.norm(shift[:3]) <= result.rotation_pixel_bound_rad
    assert result.depth_scale_units * np.linalg.norm(shift[3:]) <= result.center_pixel_bound_units


def test_jacobian_agrees_with_actual_pose_perturbation():
    points, rotation, calibration, _ = cloud(24)
    scale = float(np.median(points[:, 2]))
    expected = _dimensionless_jacobian(points, rotation, calibration, scale)

    def project(value):
        image = value @ calibration.T
        return (image[:, :2] / image[:, 2:]).reshape(-1)

    epsilon = 1e-7
    for column in range(6):
        if column < 3:
            axis = np.eye(3)[column]
            # Central differences of Exp(+-epsilon [axis]x) Xc.
            cross = np.cross(np.broadcast_to(axis, points.shape), points)
            positive = points * math.cos(epsilon) + cross * math.sin(epsilon)
            positive += np.outer(points @ axis, axis) * (1 - math.cos(epsilon))
            negative = points * math.cos(epsilon) - cross * math.sin(epsilon)
            negative += np.outer(points @ axis, axis) * (1 - math.cos(epsilon))
        else:
            delta = scale * rotation[:, column - 3] * epsilon
            positive, negative = points - delta, points + delta
        measured = (project(positive) - project(negative)) / (2 * epsilon)
        np.testing.assert_allclose(measured, expected[:, column], rtol=2e-7, atol=2e-6)


@pytest.mark.parametrize("change,reason", [
    ("nan", "invalid_finite_input_or_policy"),
    ("depth", "nonpositive_depth"),
    ("rotation", "invalid_rotation_or_pinhole_intrinsics"),
    ("skew", "invalid_rotation_or_pinhole_intrinsics"),
    ("count", "invalid_shape_or_count"),
    ("line", "near_collinear_geometry"),
    ("near_line", "near_collinear_geometry"),
])
def test_invalid_or_degenerate_observations_fail_closed(change, reason):
    points, rotation, calibration, residual = cloud()
    if change == "nan":
        residual[0, 0] = np.nan
    elif change == "depth":
        points[0, 2] = 0
    elif change == "rotation":
        rotation[0, 0] += .1
    elif change == "skew":
        calibration[0, 1] = .1
    elif change == "count":
        points, residual = points[:19], residual[:19]
    elif change in ("line", "near_line"):
        coordinate = np.linspace(-2, 2, len(points))
        points = np.column_stack((coordinate, coordinate * 2, coordinate + 12))
        if change == "near_line":
            points[:, 1] += np.random.default_rng(7).normal(0, 1e-7, len(points))
    result = estimate_pose_uncertainty(points, rotation, calibration, residual, 100.)
    assert not result.usable and result.reason == reason
    assert result.covariance is None


def test_condition_limit_and_zero_moving_scale_fail_closed():
    assert estimate_pose_uncertainty(*cloud(), 100., maximum_condition=1.01).reason == (
        "rank_deficient_or_ill_conditioned")
    assert estimate_pose_uncertainty(*cloud(), 0.).reason == "invalid_finite_input_or_policy"


@pytest.mark.parametrize("name", ["step", "pixel_error_bound_px", "max_step_fraction",
                                  "maximum_condition"])
@pytest.mark.parametrize("value", [True, "1", float("nan")])
def test_scalar_policy_types_and_nonfinite_values_are_rejected(name, value):
    kwargs = {} if name == "step" else {name: value}
    result = estimate_pose_uncertainty(*cloud(), value if name == "step" else 100., **kwargs)
    assert not result.usable
    assert result.reason == ("invalid_finite_input_or_policy" if isinstance(value, float)
                             else "invalid_scalar_type")


def test_robust_residual_scale_and_inputs_unchanged():
    args = cloud()
    originals = [a.copy() for a in args]
    base = estimate_pose_uncertainty(*args, 100.)
    for actual, before in zip(args, originals, strict=True):
        np.testing.assert_array_equal(actual, before)
    points, rotation, calibration, residual = cloud()
    residual *= 8
    noisy = estimate_pose_uncertainty(points, rotation, calibration, residual, 100.)
    assert noisy.noise_sigma_px > base.noise_sigma_px
    assert noisy.center_std_units > base.center_std_units
    residual[:2] = 1000
    contaminated = estimate_pose_uncertainty(points, rotation, calibration, residual, 100.)
    assert contaminated.noise_sigma_px < 2
