"""Only synthetic local trajectories. No captures, calibration files or controls."""

import math
from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot.black_russia_frame_coverage import (
    _MODELS,
    FrameCoverage,
    FramePose,
    _screen_bounds,
    frame_coverage,
)

POSE = FramePose((0.0, 0.0), 0.0, True)
STRAIGHT = ((2, 0), (12, 0))


def inspect(path=STRAIGHT, pose=POSE, width=1.0, masks=()):
    return frame_coverage(path, pose, band_m=width, occlusions=masks)


def test_no_reported_limit_is_never_an_authorization():
    q = inspect()
    assert q.reason == "no_limit_found"
    assert q.first_limit_m is None and q.center_exit_m is None
    assert q.min_margin_px > 0
    assert not hasattr(q, "clear")
    assert inspect(pose=replace(POSE, trusted=False)) == FrameCoverage()


@pytest.mark.parametrize("side", [-1, 1])
def test_nominal_exit_is_exact_and_band_limit_is_earlier(side):
    root = math.sqrt(0.5)
    path = [(s * root, s * side * root) for s in (2, 5, 14)]
    q = inspect(path)
    f, _, _, setback = _MODELS[0]
    distance = 544 * setback / (root * (f - 544))
    assert q.center_exit_m == pytest.approx(distance - 2)
    assert q.reason == "crop_limit"
    assert 0 < q.first_limit_m < q.center_exit_m
    assert q.min_margin_px < 0
    # Moving the camera to the body direction tests a different projection.
    assert inspect(path, replace(POSE, yaw=45 * side)).reason == "no_limit_found"


def test_whole_band_even_if_centre_is_inside():
    path = ((2, 0), (10, 7))
    narrow = inspect(path, width=0.1)
    wide = inspect(path)
    assert narrow.reason == "no_limit_found"
    assert wide.reason == "crop_limit" and wide.center_exit_m is None
    assert wide.first_limit_m > 7
    for extra in ({"yaw_error_deg": 4}, {"position_error_m": 0.5}):
        stressed = inspect(path, replace(POSE, **extra))
        assert stressed.first_limit_m < wide.first_limit_m
        assert stressed.min_margin_px < wide.min_margin_px


def test_mask_between_vertices_is_not_skipped():
    masks = ((957, 502, 964, 513),)
    assert inspect(((2, 0), (3, 0)), width=0.1, masks=masks).reason == "no_limit_found"
    assert inspect(((11, 0), (12, 0)), width=0.1, masks=masks).reason == "no_limit_found"
    q = inspect(width=0.1, masks=masks)
    assert q.reason == "mask_limit"
    assert 3.8 <= q.first_limit_m <= 4.2
    assert q.center_exit_m is None and q.min_margin_px < 0
    # An explicit mask in the rider region also rules out a near-field check.
    q = inspect(((2, 0), (4, 0)), masks=((830, 420, 1080, 840),))
    assert q.reason == "mask_limit" and q.first_limit_m == 0


def test_near_cap_and_path_leaving_then_returning():
    near = inspect(((0, 0), (2, 0)))
    assert near.reason == "crop_limit" and near.first_limit_m == 0
    curve = inspect(((4, 0), (5, 6), (7, 0)))
    assert curve.reason == "crop_limit"
    assert 0 < curve.first_limit_m < curve.center_exit_m < math.hypot(1, 6)
    assert inspect(((0, 8), (1, 8))).center_exit_m == 0


def test_rotated_numpy_coordinates_and_nonmutation():
    points = np.array([[30, -10], [40, -2]], dtype=np.float64)
    points.flags.writeable = False
    pose = FramePose(np.array((28.0, -10.0)), np.float32(0.0), True)
    q = inspect(points, pose)
    same = inspect(((2, 0), (12, 8)))
    assert q == same
    rotated = inspect(((0, 2), (-8, 12)), replace(POSE, yaw=90))
    assert q.reason == rotated.reason
    assert q.first_limit_m == pytest.approx(rotated.first_limit_m)
    assert q.min_margin_px == pytest.approx(rotated.min_margin_px)


def test_disk_projection_contains_every_sampled_boundary():
    for model in _MODELS:
        f, horizon, k, z = model
        for d, right, radius in ((2, 0, 1.4), (5, -4, 2.2), (9, 7, 1.5)):
            x, y, u, v = _screen_bounds(model, d, right, radius)
            for theta in np.linspace(0, 2 * math.pi, 721):
                depth = d + z + radius * math.cos(theta)
                a = 960 + f * (right + radius * math.sin(theta)) / depth
                b = horizon + k / depth
                assert x + 6 - 1e-8 <= a <= u - 6 + 1e-8
                assert y + 3 - 1e-8 <= b <= v - 3 + 1e-8


def test_even_one_singular_camera_or_invalid_tail_is_unknown():
    assert inspect(((0, 0), (1, 0)), replace(POSE, position_error_m=3), 3) == FrameCoverage()
    # Do not stop validation on an apparently conclusive early blind spot.
    for bad in ((0, 0), (float("nan"), 0), (1, False), (20, 0), (3,), None):
        assert inspect(((0, 8), (0, 0), bad)) == FrameCoverage()


@pytest.mark.parametrize(
    "bad",
    [
        {},
        None,
        replace(POSE, trusted=1),
        replace(POSE, xy=(0, float("inf"))),
        replace(POSE, xy="00"),
        replace(POSE, yaw=181),
        replace(POSE, yaw=float("nan")),
        replace(POSE, yaw_error_deg=0),
        replace(POSE, yaw_error_deg=21),
        replace(POSE, position_error_m=0.01),
        replace(POSE, position_error_m=4),
    ],
)
def test_pose_must_be_verified_finite_and_uncertainty_cannot_be_removed(bad):
    assert inspect(pose=bad) == FrameCoverage()


@pytest.mark.parametrize(
    "path",
    [
        None,
        (),
        ((1, 2),),
        ((-2, 0), (1, 0)),
        ((1, 0), (17, 0)),
        ((1, 0), (12, 0), (1, 0)),
        [(1, 2)] * 193,
        np.array(1),
        ((0, 0), (0, 0)),
    ],
)
def test_malformed_or_unsupported_polyline(path):
    assert inspect(path) == FrameCoverage()


def test_explicit_native_occlusions_and_positive_band_required():
    for masks in (
        None,
        ("1234",),
        [(1, 1, 2, 2)] * 33,
        [(0, 0, 1921, 1080)],
        [(1, 1, 1, 4)],
        [(1, 2, 5, 0)],
        [(1, 0, 4, math.nan)],
    ):
        assert inspect(masks=masks) == FrameCoverage()
    for width in (0, -1, True, 4, None, math.inf, math.nan):
        assert inspect(width=width) == FrameCoverage()
