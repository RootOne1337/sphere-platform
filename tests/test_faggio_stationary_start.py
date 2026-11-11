"""Verify that stationary acquisition never grants input before current evidence."""

import hashlib
from dataclasses import replace

import pytest

from motor_worker.route_localization import RoutePose
from motor_worker.vehicle_route import VehicleRouteFollower
from scripts.pilot.browser_route_lab.faggio_visual_pace import VisualPace, VisualPaceFollower
from tests import test_motor_route_localization as fixtures


class StationaryVisualPaceFollower(VisualPaceFollower):
    ALLOW_PENDING_SPEED_STARTUP = True


@pytest.fixture
def acquire():
    geometry = fixtures.SparseLocalizationTests('test_blank_real_rgb_has_no_pose')
    geometry.setUp()
    route = geometry.route
    pace = VisualPace(route)
    now, sequence = 10., 0
    views = (geometry.np.eye(3),) * len(route.camera_trace)
    options = dict(clock=lambda: now, reference_rotations=views)
    follower = StationaryVisualPaceFollower(route, pace, pace_cap=12, **options)
    visual_default = VisualPaceFollower(route, pace, pace_cap=12, **options)
    production = VehicleRouteFollower(route, pace, **options)

    def observe(*, state='confirming', value=None, measured=False, elapsed=.125, digest=None,
                speed_changes=None, motion_active=False, delay=0., **changes):
        nonlocal now, sequence
        now += elapsed
        sequence += 1
        digest = digest or hashlib.sha256(str(sequence).encode()).hexdigest()
        pose = RoutePose(state, 'test', route.id, route.world_revision, 'e' * 32, sequence,
                         now - delay, now, digest, (960, 540), center=(0., 0., 0.),
                         rotation=(1., 0., 0., 0., 1., 0., 0., 0., 1.), segment=0,
                         progress_units=0., cross_track_units=0., inliers=100, median_error_px=.6)
        pose = replace(pose, **changes)
        speed = dict(status='accepted', visual_pace=pace.observe(pose, now) if measured else value,
                     epoch=pose.capture_epoch, sequence=pose.receiver_sequence,
                     received_at=pose.received_at, source_rgb_sha256=pose.source_rgb_sha256)
        speed.update(speed_changes or {})
        legacy = [driver.observe(pose, speed, motion_active=motion_active) for driver in (visual_default, production)]
        return follower.observe(pose, speed, motion_active=motion_active), legacy

    return observe


def test_distinct_stationary_poses_can_confirm_while_visual_speed_is_pending(acquire):
    for count in (1, 2):
        plan, legacy = acquire(measured=True)
        assert (plan['reason'], plan['pedal'], plan['confirmationValidCount']) == (
            'vehicle_speed_unconfirmed', 'coast', count)
        assert not plan['speedAccepted']
        assert all(result['confirmationValidCount'] == 0 for result in legacy)

    plan, _ = acquire(state='localized', measured=True)
    assert (plan['phase'], plan['pedal'], plan['confirmationValidCount']) == ('following', 'throttle', 3)
    assert plan['speedAccepted'] and plan['observedVisualPace'] == 0.


def test_current_speed_and_localized_pose_remain_required(acquire):
    for _ in range(2):
        acquire()
    no_speed, _ = acquire(state='localized')
    provisional, _ = acquire(value=0.)
    ready, _ = acquire(state='localized', value=0.)

    assert (no_speed['reason'], no_speed['confirmationValidCount']) == ('vehicle_speed_unconfirmed', 3)
    assert (provisional['reason'], provisional['confirmationValidCount']) == ('vehicle_confirming_current_position', 4)
    assert [plan['pedal'] for plan in (no_speed, provisional, ready)] == ['coast', 'coast', 'throttle']


def test_repeated_rgb_supplies_no_extra_vote(acquire):
    acquire(digest='a' * 64)
    repeated, _ = acquire(digest='a' * 64)
    too_few, _ = acquire(state='localized', value=0.)
    assert (repeated['confirmationValidCount'], repeated['pedal']) == (1, 'coast')
    assert (too_few['confirmationValidCount'], too_few['pedal']) == (2, 'coast')


@pytest.mark.parametrize('observation', [
    {'speed_changes': {'source_rgb_sha256': 'a' * 64}},
    {'delay': .27, 'elapsed': .4},
    {'cross_track_units': 17., 'center': (17., 0., 0.)},
    {'state': 'unknown', 'reason': 'route_pose_discontinuity', 'inliers': 0},
    {'motion_active': True},
])
def test_unqualified_startup_frame_cannot_build_evidence(acquire, observation):
    acquire()
    plan, _ = acquire(**observation)
    assert (plan['confirmationValidCount'], plan['pedal']) == (0, 'coast')
    ready, _ = acquire(state='localized', value=0.)
    assert (ready['confirmationValidCount'], ready['pedal']) == (1, 'coast')


def test_startup_votes_age_out_while_frames_repeat(acquire):
    acquire(digest='a' * 64)
    acquire(digest='b' * 64)
    for _ in range(4):
        acquire(state='unknown', inliers=0, reason='route_repeated_rgb_not_independent',
                digest='b' * 64, elapsed=.3)
    plan, _ = acquire(state='localized', value=0.)
    assert (plan['confirmationValidCount'], plan['pedal']) == (1, 'coast')
