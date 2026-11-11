"""Measure new reference evidence separately from temporal-flow correspondences."""

from types import SimpleNamespace

import cv2 as cv
import numpy as np
import pytest

from scripts.pilot.browser_route_lab import reference_seeded_refresh as refresh


@pytest.fixture
def observations(monkeypatch):
    rng = np.random.default_rng(77)
    points = rng.uniform([-8., -5., 9.], [8., 5., 26.], size=(250, 3))
    tracked, new = points[:80], points[80:]
    references = [tracked, tracked, np.vstack((tracked[:30], new[:110], new[:5])),
                  np.vstack((tracked[:24], new[60:])), tracked]
    offsets = np.r_[0, np.cumsum([len(world) for world in references])]
    world = np.vstack(references)
    K = np.array([[470., 0., 479.5], [0., 470., 269.5], [0., 0., 1.]])
    localizer = SimpleNamespace(
        np=np, cv=cv, K=K, lengths=np.ones(4), cumulative=np.arange(5, dtype=float),
        reference_times=np.array([0., .25, .50, .75, 1.]),
        _nearest=lambda _: (2, 2.4, 0.),
        _allows_verified_center=lambda center: np.linalg.norm(center) < .25,
        _competing_pose=lambda a, b: np.linalg.norm(a[0] - b[0]) > .1,
        _cache=SimpleNamespace(arrays={'xyz': world, 'offsets': offsets}),
    )
    center, rotation = np.zeros(3), np.eye(3)
    pixels, _ = refresh._project(localizer, tracked, center, rotation)
    gray = np.zeros((540, 960), np.uint8)
    calls = []

    def measure(tracker, image, index, *, initial_pixels, point_indices, verify):
        a, b = offsets[index:index + 2]
        candidate = world[a:b][point_indices]
        assert tracker is localizer and image is gray
        assert len(initial_pixels) == len(candidate)
        assert len(candidate) == len(np.unique(candidate, axis=0))
        assert not {tuple(x) for x in candidate} & {tuple(x) for x in tracked}
        calls.append(index)
        measured, _ = refresh._project(localizer, candidate, center, rotation)
        measured += rng.normal(0., .12, measured.shape)
        return len(candidate), verify(candidate, measured)

    monkeypatch.setattr(refresh, 'evaluate_reference', measure)
    return localizer, gray, tracked, pixels, calls


def test_novel_landmarks_from_two_nearby_views_refresh_the_current_pose(observations):
    localizer, gray, tracked, pixels, calls = observations
    result = refresh.measure_seeded_reference_refresh(localizer, gray, tracked, pixels)
    assert result is not None and result.reference_indices == (2, 3)
    assert calls == [2, 3]
    assert min(result.novel_inliers) >= 24 and result.seed_held[0] >= 8
    assert all(held[0] >= 8 and held[2] >= 5 for held in result.reference_held)
    assert len(result.world) == len(np.unique(result.world, axis=0))
    assert result.solution[2] > len(tracked)
    assert np.linalg.norm(result.solution[0]) < .02


def test_insufficient_causal_held_out_observations_never_search_references(observations, monkeypatch):
    localizer, gray, tracked, pixels, calls = observations
    monkeypatch.setattr(refresh, 'fit_partition', lambda p: np.arange(len(p)) < 55)
    damaged = pixels.copy()
    damaged[55:] += [8., 0.]
    assert refresh.measure_seeded_reference_refresh(localizer, gray, tracked, damaged) is None
    assert calls == []


def test_pose_outside_control_envelope_never_searches_references(observations):
    localizer, gray, tracked, pixels, calls = observations
    localizer._allows_verified_center = lambda _: False
    assert refresh.measure_seeded_reference_refresh(localizer, gray, tracked, pixels) is None
    assert calls == []


def test_expiring_frame_cannot_contribute_a_refresh(observations):
    localizer, gray, tracked, pixels, calls = observations
    checks = iter((True, True, True, False))
    assert refresh.measure_seeded_reference_refresh(localizer, gray, tracked, pixels,
                                                    fresh=lambda: next(checks)) is None
    assert calls == [2]


def test_previous_reference_landmarks_cannot_count_as_new(observations):
    localizer, gray, tracked, pixels, calls = observations
    result = refresh.measure_seeded_reference_refresh(localizer, gray, tracked, pixels,
                                                     excluded_world=localizer._cache.arrays['xyz'])
    assert result is None
    assert calls == []
