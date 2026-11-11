"""The lab bridge carries one fresh pose through a native-reference miss."""

import uuid

import numpy as np
import pytest

from scripts.pilot.browser_route_lab import reference_neighborhood
from scripts.pilot.browser_route_lab.reference_temporal import (
    REFRESH_BRIDGE_POLICY,
    ReferenceTemporalLocalizer,
)
from tests.test_browser_route_reference_temporal import confirm, observe, stationary_lk
from tests.test_route_reference_lk import loaded


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    class Localizer(ReferenceTemporalLocalizer):
        ALLOW_REFRESH_BRIDGE = True

    route, _, _ = loaded(tmp_path)
    now = [10.]
    tracker = Localizer(route, capture_epoch=str(uuid.uuid4()), episode_id=str(uuid.uuid4()),
                        goal_revision=str(uuid.uuid4()), clock=lambda: now[0])
    world = route._lease.arrays['xyz'][:40]
    pixels = route._lease.arrays['pixels'][:40].astype(np.float64)
    try:
        def reference(owner, gray, at):
            return (40, owner._verify_correspondences(world, pixels)) if at == 0 else (0, None)

        monkeypatch.setattr(reference_neighborhood, 'evaluate_reference', reference)
        pairs = stationary_lk(monkeypatch, tracker)
        confirm(tracker, now)
        for sequence, time in enumerate((10.4, 10.6, 10.8), 4):
            now[0] = time
            assert observe(tracker, now, sequence).state == 'localized'
        now[0] = 11.02
        yield tracker, now, world, pixels, pairs
    finally:
        tracker.close()
        route.close()


@pytest.mark.parametrize('refresh_recovers', [False, True])
def test_current_flow_can_bridge_only_one_reference_miss(bridge, monkeypatch, refresh_recovers):
    tracker, now, world, pixels, pairs = bridge
    stamp = tracker._reference_at
    checked = []

    def refresh(owner, gray, at):
        sequence = int(gray[0, 0])
        checked.append(sequence)
        if sequence == 8 and at == 0 and refresh_recovers:
            return 40, owner._verify_correspondences(world, pixels)
        return 0, None

    monkeypatch.setattr(reference_neighborhood, 'evaluate_reference', refresh)
    pose = observe(tracker, now, 7)
    assert pose.state == 'localized' and pose.inliers == 40
    assert tracker.verification_policy.endswith(REFRESH_BRIDGE_POLICY)
    assert tracker.last_diagnostic['referenceRefreshBridgeAccepted']
    assert tracker.last_diagnostic['referenceRefreshVerifiedCandidateCount'] == 0
    assert tracker._reference_at == stamp and tracker._anchor_received == now[0]
    assert pairs[-2:] == [(6., 7.), (7., 6.)]

    previous_flows = len(pairs)
    now[0] = 11.1  # Still inside the one-frame time allowance.
    following = observe(tracker, now, 8)
    assert 7 in checked and 8 in checked and len(pairs) == previous_flows
    assert 'referenceRefreshBridgeAttempted' not in tracker.last_diagnostic
    if refresh_recovers:
        assert following.state == 'localized'
        assert tracker._reference_at == now[0]
        assert not tracker._refresh_bridge_used
    else:
        assert following.state == 'unknown'
        assert tracker._anchors is tracker._reference_at is None


def test_ambiguous_reference_does_not_try_bridge(bridge, monkeypatch):
    tracker, now, world, pixels, pairs = bridge

    def ambiguous(owner, gray, at):
        if at > 1:
            return 0, None
        return 40, owner._verify_correspondences(world + [1. + 2 * at, 0., 0.], pixels)

    monkeypatch.setattr(reference_neighborhood, 'evaluate_reference', ambiguous)
    previous_flows = len(pairs)
    assert observe(tracker, now, 7).state == 'unknown'
    assert tracker.last_diagnostic['verifiedCandidateCount'] == 2
    assert len(pairs) == previous_flows


@pytest.mark.parametrize('boundary', ['anchor_gap', 'reference_age', 'frame_expiry'])
def test_bridge_respects_adjacent_age_and_frame_freshness(bridge, monkeypatch, boundary):
    tracker, now, _, _, pairs = bridge
    if boundary == 'anchor_gap':
        now[0] = 11.08  # Age below 1.05s, but anchor gap above 0.25s.
    elif boundary == 'reference_age':
        tracker._reference_at = 9.9  # Fresh anchor, but age above 1.05s.

    def miss(*_args):
        if boundary == 'frame_expiry':
            now[0] = 11.3  # The current RGB expired during reference search.
        return 0, None

    monkeypatch.setattr(reference_neighborhood, 'evaluate_reference', miss)
    previous_flows = len(pairs)
    pose = observe(tracker, now, 7)
    assert pose.state == 'unknown'
    assert len(pairs) == previous_flows
    assert 'referenceRefreshBridgeAttempted' not in tracker.last_diagnostic
    assert tracker._anchors is tracker._reference_at is None


def test_bridge_must_pass_current_pose_continuity(bridge, monkeypatch):
    tracker, now, world, _, _ = bridge
    monkeypatch.setattr(reference_neighborhood, 'evaluate_reference', lambda *_args: (0, None))
    monkeypatch.setattr(tracker, '_motion_limit', lambda *_args: .01)

    def moved_image(old, current, pixels, _unused, **_options):
        shifted = pixels.copy()
        displacement = 500 * .08 / world[:, 2]
        shifted[:, 0, 0] += displacement if old.mean() > current.mean() else -displacement
        return shifted, np.ones((len(pixels), 1), np.uint8), np.zeros((len(pixels), 1), np.float32)

    monkeypatch.setattr(tracker.cv, 'calcOpticalFlowPyrLK', moved_image)
    assert observe(tracker, now, 7).reason == 'route_pose_discontinuity'
    assert tracker.last_diagnostic['referenceRefreshBridgeAttempted']
    assert 'referenceRefreshBridgeAccepted' not in tracker.last_diagnostic
    assert tracker._anchors is tracker._reference_at is None
