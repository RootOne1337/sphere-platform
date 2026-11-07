"""The offline provider may propose measured pixels; the localizer owns pose evidence."""
import hashlib
import uuid
from contextlib import closing

import numpy as np
import pytest

from motor_worker.policy import PolicyFrame
from motor_worker.route_localization import RouteLocalizer
from scripts.pilot.check_vehicle_measured_provider import (
    Measurements,
    experiment_tracker,
    rows_for_native_matches,
)
from tests.test_route_reference_lk import loaded


@pytest.mark.parametrize('native_id', [True, -1, 999, 2**64, 1.5])
def test_provider_adapter_rejects_invalid_or_uncached_native_id(native_id):
    bank = {'native_ids': np.array([1, 2, 1], dtype=np.uint64)}
    with pytest.raises(ValueError, match='vehicle_measured_provider_native_id'):
        rows_for_native_matches(bank, {native_id: (None, (10, 20))})


def test_provider_pixels_are_verified_against_sealed_world_rows(tmp_path, monkeypatch):
    route, _, _ = loaded(tmp_path)
    capture, episode, revision = [str(uuid.uuid4()) for _ in range(3)]
    calls = []

    def provider_factory(bank):
        with pytest.raises(ValueError):
            bank['pixels'][1] = 0

        def candidates(frame, anchor):
            assert not frame.gray.flags.writeable
            assert anchor is None
            # Even a supplied XYZ far outside this map cannot reach PnP.
            matches = {i: ((999, 999, 999), bank['pixels'][i]) for i in range(1, 25)}
            yield rows_for_native_matches(bank, matches)

        return candidates

    def reject(tracker, world, pixels):
        np.testing.assert_array_equal(world, tracker._cache.arrays['xyz'][1:25])
        np.testing.assert_array_equal(pixels, tracker._cache.arrays['pixels'][1:25])
        return None

    monkeypatch.setattr(RouteLocalizer, '_verify_correspondences', reject)
    tracker_type = experiment_tracker(provider_factory, cache_sha=route.cache_sha256,
                                      geometry_sha=route.source_geometry_sha256, invocations=calls)
    rgb = bytes(960 * 540 * 3)
    with closing(route), closing(tracker_type(
            route, capture_epoch=capture, episode_id=episode, goal_revision=revision, clock=lambda: 1.0)) as tracker:
        stale = PolicyFrame(capture, 1, .7, 960, 540, bytes([1]) * len(rgb))
        assert tracker.observe(stale, episode_id=episode, goal_revision=revision, scene='active').state == 'unknown'
        assert not calls

        fresh = PolicyFrame(capture, 2, 1.0, 960, 540, rgb)
        result = tracker.observe(fresh, episode_id=episode, goal_revision=revision, scene='active')
        assert result.state == 'unknown'
        assert result.center is None
        assert calls == [dict(sequence=2, rgbSha256=hashlib.sha256(rgb).hexdigest(),
                              candidates=[dict(stage='cold', pairs=24, verifiedInliers=0)], winner=None)]


def test_provider_rejects_duplicate_world_identity_across_reference_views(tmp_path):
    route, _, _ = loaded(tmp_path)
    capture, episode, revision = [str(uuid.uuid4()) for _ in range(3)]

    def provider_factory(bank):
        def candidates(_frame, _anchor):
            rows = np.array([1, 41])
            yield Measurements(rows, bank['pixels'][rows])
        return candidates

    tracker_type = experiment_tracker(provider_factory, cache_sha=route.cache_sha256,
                                      geometry_sha=route.source_geometry_sha256, invocations=[])
    with closing(route), closing(tracker_type(
            route, capture_epoch=capture, episode_id=episode, goal_revision=revision, clock=lambda: 1.0)) as tracker:
        fresh = PolicyFrame(capture, 1, 1.0, 960, 540, bytes(960 * 540 * 3))
        with pytest.raises(ValueError, match='vehicle_measured_provider_duplicate_landmark'):
            tracker.observe(fresh, episode_id=episode, goal_revision=revision, scene='active')
