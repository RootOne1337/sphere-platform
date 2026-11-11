from types import SimpleNamespace

import cv2 as cv
import numpy as np
import pytest

from scripts.pilot.browser_route_lab.focal_recovery import (
    fit_partition,
    fit_query_focal,
    prefer_adaptive,
    query_calibration,
)


@pytest.fixture
def projected_scene():
    pytest.importorskip('scipy.optimize')
    random = np.random.default_rng(42)
    world = random.uniform((-5, -3, 6), (5, 3, 18), (220, 3))
    base = np.array([[510., 0., 480.], [0., 520., 270.], [0., 0., 1.]])
    rvec = np.array([.04, -.06, .03])
    translation = np.array([.5, -.2, .3])
    pixels = cv.projectPoints(world, rvec, translation, query_calibration(base, 1.17), None)[0].reshape(-1, 2)
    visible = ((pixels >= 0) & (pixels < (960, 540))).all(axis=1)
    return world[visible], pixels[visible], base, -cv.Rodrigues(rvec)[0].T @ translation


def test_query_focal_fits_pose_without_mutating_recorded_calibration(projected_scene):
    world, pixels, base, center = projected_scene
    original = base.copy()
    pose = fit_query_focal(world, pixels, base)
    assert pose is not None
    assert pose.factor == pytest.approx(1.17, abs=1e-4)
    assert pose.center == pytest.approx(center, abs=1e-4)
    assert pose.held_inliers == int((~fit_partition(pixels)).sum())
    assert np.array_equal(base, original)


def test_held_out_world_associations_cannot_supply_training_support(projected_scene):
    world, pixels, base, _ = projected_scene
    held = ~fit_partition(pixels)
    world[held] = np.roll(world[held], 1, axis=0)
    assert fit_query_focal(world, pixels, base) is None


def test_no_adaptive_promotion_for_a_tie_against_nominal():
    nominal = SimpleNamespace(held_inliers=12, held_error_px=1.4)
    assert not prefer_adaptive(None, nominal)
    assert not prefer_adaptive(SimpleNamespace(held_inliers=12, held_error_px=1.3), nominal)
    assert prefer_adaptive(SimpleNamespace(held_inliers=12, held_error_px=1.1), nominal)
    assert prefer_adaptive(SimpleNamespace(held_inliers=14, held_error_px=1.4), nominal)
