"""Temporal native seeds never bypass current geometry or a mandatory refresh."""

import uuid

import numpy as np
import pytest

from motor_worker.policy import PolicyFrame
from motor_worker.route_tracking import AnchoredRouteLocalizer
from scripts.pilot.browser_route_lab import reference_neighborhood as neighborhood
from scripts.pilot.browser_route_lab.reference_temporal import ReferenceTemporalLocalizer
from tests.test_route_reference_lk import loaded


@pytest.fixture
def source(tmp_path, monkeypatch):
    native, _, _ = loaded(tmp_path)
    now = [10.]
    tracker = ReferenceTemporalLocalizer(
        native, capture_epoch=str(uuid.uuid4()), episode_id=str(uuid.uuid4()),
        goal_revision=str(uuid.uuid4()), clock=lambda: now[0],
    )
    world = native._lease.arrays['xyz'][:40]
    pixels = native._lease.arrays['pixels'][:40].astype(np.float64)
    calls = []

    def evaluate(owner, gray, at):
        calls.append(at)
        return (40, owner._verify_correspondences(world, pixels)) if at == 0 else (0, None)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', evaluate)
    try:
        yield tracker, now, world, pixels, calls
    finally:
        tracker.close()
        native.close()


def observe(tracker, now, sequence, *, epoch=None, scene='active'):
    frame = PolicyFrame(epoch or tracker.epoch, sequence, now[0], 960, 540,
                        bytes([sequence]) * (960 * 540 * 3))
    return tracker.observe(frame, episode_id=tracker.episode, goal_revision=tracker.goal, scene=scene)


def confirm(tracker, now):
    for sequence in (1, 2, 3):
        pose = observe(tracker, now, sequence)
        assert pose.state == ('localized' if sequence == 3 else 'confirming')
        now[0] += .1


def test_distinct_rgb_with_the_same_measured_pairs_does_not_reconfirm(source, monkeypatch):
    tracker, now, world, pixels, _ = source
    tracker.REQUIRE_DISTINCT_SUPPORT = True

    def measure(owner, gray, at):
        if at != 0:
            return 0, None
        sample = int(gray[0, 0])
        ids = slice(None, None, -1) if sample == 2 else slice(None, 41 - sample)
        return 40, owner._verify_correspondences(world[ids], pixels[ids])

    monkeypatch.setattr(neighborhood, 'evaluate_reference', measure)
    assert observe(tracker, now, 1).state == 'confirming'
    now[0] += .1
    duplicate = observe(tracker, now, 2)
    assert duplicate.state == 'unknown' and duplicate.reason == 'route_pose_not_verified'
    assert tracker.last_diagnostic['exactSupportVoteWithheld']
    assert tracker.last_diagnostic['confirmationValidCount'] == 1
    assert tracker._anchors is None
    now[0] += .1
    assert observe(tracker, now, 3).state == 'confirming'
    now[0] += .1
    assert observe(tracker, now, 4).state == 'localized'
    assert tracker.last_diagnostic['confirmationValidCount'] == 3
    now[0] += .1
    assert observe(tracker, now, 5, scene='menu').state == 'unknown'
    assert tracker._support_by_sequence == {}


def stationary_lk(monkeypatch, tracker):
    pairs = []

    def flow(old, current, pixels, unused, **kwargs):
        pairs.append((float(old.mean()), float(current.mean())))
        return pixels.copy(), np.ones((len(pixels), 1), np.uint8), np.zeros((len(pixels), 1), np.float32)

    monkeypatch.setattr(tracker.cv, 'calcOpticalFlowPyrLK', flow)
    return pairs


def test_flow_begins_only_after_three_current_reference_confirmations_and_keeps_reference_timestamp(source, monkeypatch):
    tracker, now, world, _, calls = source
    pairs = stationary_lk(monkeypatch, tracker)
    for sequence in (1, 2, 3):
        pose = observe(tracker, now, sequence)
        assert pose.inliers == 40
        assert not pairs
        now[0] += .1
    stamp = tracker._reference_at
    native_calls = len(calls)
    winners = []
    solve = tracker._solve

    def capture(*args):
        result = solve(*args)
        winners.append(tracker._winner_current_verified)
        return result

    monkeypatch.setattr(tracker, '_solve', capture)
    for sequence in (4, 5):
        pose = observe(tracker, now, sequence)
        assert pose.state == 'localized'
        assert tracker.last_diagnostic['method'] == 'native_reference_temporal_flow'
        assert tracker._reference_at == stamp
        assert tracker._anchor_received == now[0]
        np.testing.assert_allclose(tracker.xyz, world)
        assert not tracker.xyz.flags.writeable and len(tracker.xyz) <= 512
        now[0] += .1
    assert winners == [True, True]
    assert len(calls) == native_calls
    assert pairs == [(3., 4.), (4., 3.), (4., 5.), (5., 4.)]
    assert float(tracker._anchors[0].mean()) == 5.


@pytest.mark.parametrize('kind', ['miss', 'ambiguous'])
def test_failed_mandatory_native_refresh_cannot_fall_back_to_flow(source, monkeypatch, kind):
    tracker, now, world, pixels, _ = source
    confirm(tracker, now)
    tracker._reference_at = now[0] - tracker.MAX_REFERENCE_AGE
    monkeypatch.setattr(AnchoredRouteLocalizer, '_flow', lambda owner: pytest.fail('expired reference used flow'))

    def refresh(owner, gray, at):
        if kind == 'miss' or at > 1:
            return 0, None
        shifted = world + ([1., 0., 0.] if at == 0 else [3., 0., 0.])
        return 40, owner._verify_correspondences(shifted, pixels)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', refresh)
    pose = observe(tracker, now, 4)
    assert pose.state == 'unknown'
    assert tracker.last_diagnostic['referenceRefreshRequired']
    assert tracker._anchors is tracker.xyz is tracker._reference_at is None


def test_adjacent_frame_gap_requires_a_new_native_measurement(source, monkeypatch):
    tracker, now, _, _, calls = source
    confirm(tracker, now)
    now[0] += .2  # 300ms since the last accepted image, inside the base500ms observation gap.
    monkeypatch.setattr(AnchoredRouteLocalizer, '_flow', lambda owner: pytest.fail('non-adjacent flow'))
    before = len(calls)
    pose = observe(tracker, now, 4)
    assert pose.state == 'localized' and len(calls) == before + 3
    assert tracker._reference_at == now[0]


def test_rejected_current_native_pose_never_seeds_staged_world_points(source, monkeypatch):
    tracker, now, world, pixels, _ = source
    confirm(tracker, now)
    tracker._reference_at = now[0] - 1.

    def outside(owner, gray, at):
        return (40, owner._verify_correspondences(world + [3., 0., 0.], pixels)) if at == 0 else (0, None)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', outside)
    pose = observe(tracker, now, 4)
    assert pose.reason == 'route_outside_observed_corridor'
    assert tracker._anchors is tracker.xyz is tracker._reference_at is None
    assert tracker._staged_anchors is None


def test_reference_age_is_an_explicit_lab_parameter_and_flow_does_not_renew_it(source, monkeypatch):
    tracker, now, _, _, calls = source
    confirm(tracker, now)
    tracker.MAX_REFERENCE_AGE = 3.2
    tracker._reference_at = now[0] - 1.6
    stamp, before = tracker._reference_at, len(calls)
    stationary_lk(monkeypatch, tracker)
    assert observe(tracker, now, 4).state == 'localized'
    assert tracker._reference_at == stamp and len(calls) == before
    assert tracker.last_diagnostic['referenceAgeSeconds'] == pytest.approx(1.6)


def test_cross_capture_clears_anchors_without_running_flow_or_reference_matching(source, monkeypatch):
    tracker, now, _, _, _ = source
    confirm(tracker, now)
    monkeypatch.setattr(AnchoredRouteLocalizer, '_flow', lambda owner: pytest.fail('cross-capture flow'))
    monkeypatch.setattr(neighborhood, 'evaluate_reference', lambda *args: pytest.fail('cross-capture reference'))
    pose = observe(tracker, now, 4, epoch=str(uuid.uuid4()))
    assert pose.reason == 'route_binding_retired'
    assert tracker.retired and tracker._anchors is tracker.xyz is tracker._reference_at is None
    assert not tracker._anchor_localized


@pytest.mark.parametrize(('times', 'prior_votes', 'final_state'), [
    ((10., 10.1, 10.2, 10.3, 10.4, 10.5, 10.6), 2, 'localized'),
    ((10., 10.01, 10.02, 10.3, 10.6, 10.95, 11.1), 1, 'confirming'),
])
def test_flow_uses_last_admitted_state_before_the_next_confirmation_vote(
    source, monkeypatch, times, prior_votes, final_state,
):
    tracker, now, world, pixels, _ = source
    native_calls = []

    def reference(owner, gray, at):
        native_calls.append(at)
        if int(gray[0, 0]) in (4, 5) or at != 0:
            return 0, None
        return 40, owner._verify_correspondences(world, pixels)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', reference)
    pairs = stationary_lk(monkeypatch, tracker)
    flow = AnchoredRouteLocalizer._flow
    monkeypatch.setattr(AnchoredRouteLocalizer, '_flow',
                        lambda owner: None if int(owner._gray[0, 0]) in (4, 5) else flow(owner))
    for sequence in range(1, 7):
        now[0] = times[sequence - 1]
        pose = observe(tracker, now, sequence)
        if sequence in (4, 5):
            assert pose.state == 'unknown' and not tracker._anchor_localized
        if sequence == 6:
            assert pose.state == 'localized' and tracker.confirmations == 3
            assert tracker._anchor_localized
    before = len(native_calls)
    now[0] = times[6]
    pose = observe(tracker, now, 7)
    assert pose.state == final_state and pose.inliers == 40
    assert len(native_calls) == before
    assert pairs == [(6., 7.), (7., 6.)]
    assert tracker.last_diagnostic['method'] == 'native_reference_temporal_flow'
    assert tracker.last_diagnostic['temporalPriorConfirmationCount'] == prior_votes
    assert tracker.last_diagnostic['temporalAnchorLocalized']
    assert tracker._anchor_localized is (final_state == 'localized')
    if final_state == 'confirming':
        now[0] += .1
        pose = observe(tracker, now, 8)
        assert pose.state == 'localized'
        assert len(native_calls) == before + 3
        assert tracker.last_diagnostic['method'] == 'measured_reference_lk'
