"""Lab reference hints retrieve images; only current verified geometry owns poses."""

import uuid

import numpy as np
import pytest

from motor_worker.policy import PolicyFrame
from scripts.pilot.browser_route_lab import reference_neighborhood as neighborhood
from tests.test_route_reference_lk import loaded


@pytest.fixture
def source(tmp_path):
    native, _, _ = loaded(tmp_path)
    now = [10.]
    tracker = neighborhood.ReferenceNeighborhoodLocalizer(
        native, capture_epoch=str(uuid.uuid4()), episode_id=str(uuid.uuid4()),
        goal_revision=str(uuid.uuid4()), clock=lambda: now[0],
    )
    pixels = native._lease.arrays['pixels'][:40].astype(np.float64)
    world = native._lease.arrays['xyz'][:40]
    try:
        yield tracker, now, world, pixels
    finally:
        tracker.close()
        native.close()


def observe(tracker, now, sequence, *, scene='active', epoch=None):
    frame = PolicyFrame(epoch or tracker.epoch, sequence, now[0], 960, 540,
                        bytes([sequence]) * (960 * 540 * 3))
    return tracker.observe(frame, episode_id=tracker.episode, goal_revision=tracker.goal, scene=scene)


def test_global_three_are_retained_and_five_local_candidates_are_bounded_and_verified_by_owner(source, monkeypatch):
    tracker, _, world, pixels = source
    # Appearance ranks9,10,11, while the last own segment6 suggests4..8.
    tracker._tiny = np.arange(11, -1, -1, dtype=np.float32)[:, None]
    tracker._gray = np.zeros((540, 960), np.uint8)
    tracker._thumbnail = lambda gray: np.zeros(1, np.float32)
    tracker.last_received = 10.
    tracker._reference_hint = 6, 9.5
    tested = []

    def evaluate(owner, gray, at):
        tested.append(at)
        assert owner is tracker and gray is tracker._gray
        return (40, owner._verify_correspondences(world, pixels)) if at == 6 else (0, None)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', evaluate)
    solved = tracker._solve()
    assert tested == [11, 10, 9, 4, 5, 6, 7, 8]
    assert solved is not None and solved[2] == 40
    assert tracker._winner_current_verified and len(tracker._verified_current) == 1
    assert tracker.last_diagnostic['globalReferenceIndices'] == [11, 10, 9]
    assert tracker.last_diagnostic['localReferenceIndices'] == [4, 5, 6, 7, 8]


@pytest.mark.parametrize(('age', 'retired', 'local'), [
    (.1, False, [0, 1, 2]), (2., False, [0, 1, 2]),
    (2.001, False, []), (0., False, []), (-.1, False, []), (.1, True, []),
])
def test_hint_is_a_deduplicated_two_second_retrieval_budget(source, monkeypatch, age, retired, local):
    tracker, _, _, _ = source
    tracker._gray = np.zeros((540, 960), np.uint8)
    tracker.last_received = 10.
    tracker._reference_hint = 0, 10. - age
    tracker.retired = retired
    calls = []
    monkeypatch.setattr(neighborhood, 'evaluate_reference', lambda owner, gray, at: (calls.append(at) or 0, None))
    assert tracker._solve() is None
    assert calls == [0, 1, 2]
    assert tracker.last_diagnostic['localReferenceIndices'] == local


def test_hint_uses_only_own_fresh_localized_segment_after_three_current_frames(source, monkeypatch):
    tracker, now, world, pixels = source
    calls = []

    def evaluate(owner, gray, at):
        calls.append(at)
        return (40, owner._verify_correspondences(world, pixels)) if at == 0 else (0, None)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', evaluate)
    for sequence in (1, 2, 3):
        pose = observe(tracker, now, sequence)
        assert pose.state == ('localized' if sequence == 3 else 'confirming')
        assert tracker._reference_hint == ((pose.segment, pose.received_at) if sequence == 3 else None)
        assert len(tracker._confirmation.slots) == sequence
        now[0] += .1
    hint = tracker._reference_hint
    monkeypatch.setattr(neighborhood, 'evaluate_reference', lambda *args: (0, None))
    pose = observe(tracker, now, 4)
    assert pose.state == 'unknown' and tracker._reference_hint == hint
    assert len(calls) == 9
    now[0] += .1
    assert observe(tracker, now, 5, scene='menu').state == 'unknown'
    assert tracker._reference_hint is None


def test_competing_global_geometry_is_not_hidden_by_a_local_hint(source, monkeypatch):
    tracker, _, world, pixels = source
    tracker._gray = np.zeros((540, 960), np.uint8)
    tracker.last_received = 10.
    tracker._reference_hint = 1, 9.9

    def competing(owner, gray, at):
        if at not in (0, 1):
            return 0, None
        shifted = world if at == 0 else world + [3., 0., 0.]
        return 40, owner._verify_correspondences(shifted, pixels)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', competing)
    assert tracker._solve() is None
    assert tracker.last_diagnostic['verifiedCandidateCount'] == 2
    assert tracker.last_diagnostic['retryReferenceIndex'] is None
    assert not tracker._winner_current_verified


@pytest.mark.parametrize('narrow', [False, True])
def test_narrow_start_support_checks_bounded_alternatives(source, monkeypatch, narrow):
    tracker, _, world, pixels = source
    tracker.CHECK_START_AMBIGUITY = True
    tracker.STARTUP_NARROW_SPAN_FRACTION = 1. if narrow else .01
    tracker._tiny = np.arange(12, dtype=np.float32)[:, None]
    tracker._gray = np.zeros((540, 960), np.uint8)
    tracker._thumbnail = lambda gray: np.zeros(1, np.float32)
    checked = []

    def evaluate(owner, gray, at):
        checked.append(at)
        if at not in (0, 7):
            return 0, None
        shift = [3., 0., 0.] if at == 7 else [0., 0., 0.]
        return 40, owner._verify_correspondences(world + shift, pixels)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', evaluate)
    solved = tracker._solve()
    if narrow:
        assert checked == list(range(8))
        assert solved is None and not tracker._winner_current_verified
        assert tracker.last_diagnostic['startupAlternativeReferenceIndices'] == list(range(3, 8))
    else:
        assert checked == [0, 1, 2]
        assert solved is not None and tracker._winner_current_verified


@pytest.mark.parametrize(('age', 'confirmations', 'hint', 'context', 'checks_context', 'conflict'), [
    (3.5, 0, 6, 'different', True, True),
    (5., 2, 6, 'same', True, False),
    (3.5, 0, 6, 'missing', True, False),
    (5.001, 0, 6, 'different', False, False),
    (3.5, 3, 6, 'different', False, False),
    (3.5, 0, 0, 'different', False, False),
])
def test_loss_context_can_only_veto_a_conflicting_current_fit(
    source, monkeypatch, age, confirmations, hint, context, checks_context, conflict,
):
    tracker, _, world, pixels = source
    tracker.CHECK_LOSS_REFERENCE = True
    tracker._tiny = np.arange(12, dtype=np.float32)[:, None]
    tracker._gray = np.zeros((540, 960), np.uint8)
    tracker._thumbnail = lambda gray: np.zeros(1, np.float32)
    tracker.last_received = 10.
    tracker.confirmations = confirmations
    tracker._reference_hint = hint, 10. - age
    measured = []
    baseline = None

    def evaluate(owner, gray, at):
        nonlocal baseline
        measured.append(at)
        if at == 0:
            baseline = owner._verify_correspondences(world, pixels)
            return 40, baseline
        if at == hint and context != 'missing':
            shift = [3., 0., 0.] if context == 'different' else [0., 0., 0.]
            return 40, owner._verify_correspondences(world + shift, pixels)
        return 0, None

    monkeypatch.setattr(neighborhood, 'evaluate_reference', evaluate)
    solved = tracker._solve()

    assert measured == ([0, 1, 2, hint] if checks_context else [0, 1, 2])
    assert tracker.last_diagnostic.get('lossReferenceIndex') == (hint if checks_context else None)
    assert tracker.last_diagnostic.get('lossReferenceConflict', False) == conflict
    if conflict:
        assert solved is None and not tracker._winner_current_verified
    else:
        assert solved[0] is baseline[0] and tracker._winner_current_verified


def test_fourth_ranked_reference_must_supply_independent_current_geometry(source, monkeypatch):
    tracker, now, world, pixels = source
    tracker._tiny = np.arange(12, dtype=np.float32)[:, None]
    tracker._thumbnail = lambda gray: np.zeros(1, np.float32)
    checked = []

    def evaluate(owner, gray, at):
        checked.append(at)
        return (40, owner._verify_correspondences(world, pixels)) if at == 3 else (0, None)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', evaluate)
    for sequence in (1, 2, 3):
        pose = observe(tracker, now, sequence)
        assert pose.state == ('localized' if sequence == 3 else 'confirming')
        assert tracker.last_diagnostic['retryReferenceIndex'] == 3
        now[0] += .1
    assert checked == [0, 1, 2, 3] * 3
    assert pose.inliers == 40


def test_gradient_retry_uses_only_unchecked_views_within_the_shared_budget(source, monkeypatch):
    tracker, _, world, pixels = source
    tracker._tiny = np.arange(12, dtype=np.float32)[:, None]
    tracker._gray = np.zeros((540, 960), np.uint8)
    tracker._thumbnail = lambda gray: np.zeros(1, np.float32)
    tracker._local_candidates = lambda: ([0, 1, 4, 5, 6], .1)
    monkeypatch.setattr(tracker._gradient_ranks, 'rank', lambda gray: np.array([4, 3, 8, 9]))
    checked = []

    def evaluate(owner, gray, at):
        checked.append(at)
        return (40, owner._verify_correspondences(world, pixels)) if at == 8 else (0, None)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', evaluate)
    assert tracker._solve()[2] == 40
    assert checked == [0, 1, 2, 4, 5, 6, 3, 8]
    assert tracker.last_diagnostic['gradientReferenceIndices'] == [8]


def test_new_capture_retires_and_clears_hint_without_evaluating_images(source, monkeypatch):
    tracker, now, _, _ = source
    tracker._reference_hint = 0, now[0] - .1
    monkeypatch.setattr(neighborhood, 'evaluate_reference', lambda *args: pytest.fail('cross-capture retrieval'))
    pose = observe(tracker, now, 1, epoch=str(uuid.uuid4()))
    assert pose.reason == 'route_binding_retired'
    assert tracker.retired and tracker._reference_hint is None


def test_future_frame_cannot_use_a_hint_or_qualify_current_geometry(source, monkeypatch):
    tracker, now, _, _ = source
    tracker._reference_hint = 0, now[0] - .1
    monkeypatch.setattr(neighborhood, 'evaluate_reference', lambda *args: pytest.fail('future-frame retrieval'))
    frame = PolicyFrame(tracker.epoch, 1, now[0] + 1., 960, 540, bytes(960 * 540 * 3))
    pose = tracker.observe(frame, episode_id=tracker.episode, goal_revision=tracker.goal, scene='active')
    assert pose.reason == 'route_scene_geometry_or_age_unqualified'
    assert tracker._reference_hint is None


def test_a_localized_pose_below_vehicle_support_does_not_create_a_hint(source, monkeypatch):
    tracker, now, world, pixels = source
    selected = np.linspace(0, len(world) - 1, 23, dtype=int)
    image = pixels + [100., 50.]
    image[selected] = pixels[selected]

    def weak_pose(owner, gray, at):
        return (40, owner._verify_correspondences(world, image)) if at == 0 else (0, None)

    monkeypatch.setattr(neighborhood, 'evaluate_reference', weak_pose)
    try:
        for sequence in (1, 2, 3):
            pose = observe(tracker, now, sequence)
            assert pose.inliers == 23
            assert tracker._reference_hint is None
            now[0] += .1
        assert pose.state == 'localized'
    finally:
        tracker.close()
