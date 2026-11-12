"""Terminal braking replays for the isolated visual browser driver."""

import hashlib
from dataclasses import replace

import numpy as np
import pytest

from motor_worker.route_localization import RoutePose
from scripts.pilot.browser_route_lab.faggio_visual_pace import VisualPace, VisualPaceFollower
from scripts.pilot.browser_route_lab.follow_faggio import motion_keys
from tests import test_motor_route_localization as fixtures


@pytest.fixture
def make_driver():
    geometry = fixtures.SparseLocalizationTests('test_blank_real_rgb_has_no_pose')
    geometry.setUp()

    def make(*, terminal_approach=True, scale=1.):
        # A 20-pace straight with 3.2 scaled distance between moving images,
        # then an idle tail. The controller has no access to metric position.
        positions = [3.2 * index * scale for index in range(41)]
        positions += [positions[-1]] * 6
        size = len(positions)
        route = replace(geometry.route,
                        camera_trace=tuple((0., 0., z) for z in positions),
                        source_seconds=tuple(index * .16 for index in range(size)),
                        reference_rgb_sha256=('a' * 64,) * size,
                        source_frame_indices=tuple(range(size)))
        now, sequence = 10., 0
        driver = VisualPaceFollower(route, VisualPace(route), clock=lambda: now,
                                    reference_rotations=(np.eye(3),) * size, pace_cap=28,
                                    start_mode='recognized_route', pursuit_lookahead_seconds=1.25,
                                    terminal_approach=terminal_approach)

        def observe(remaining, pace, *, state='localized', delay=0., elapsed=.125, wrong_heading=False,
                    mismatch=False, lateral=0.):
            nonlocal now, sequence
            now += elapsed
            sequence += 1
            progress = min(driver.total, driver.total - remaining * scale)
            digest = hashlib.sha256(str(sequence).encode()).hexdigest()
            center = (lateral * scale, 0., driver.total - remaining * scale)
            rotation = np.diag((-1., 1., -1.)) if wrong_heading else np.eye(3)
            pose = RoutePose(state, 'test', route.id, route.world_revision, 'e' * 32, sequence,
                             now - delay, now, digest, (960, 540), center=center,
                             rotation=tuple(rotation.ravel()), progress_units=progress,
                             cross_track_units=float(np.hypot(lateral, min(0., remaining)) * scale),
                             inliers=80, median_error_px=.5)
            speed = dict(status='accepted', visual_pace=pace, epoch=pose.capture_epoch,
                         sequence=sequence, received_at=pose.received_at,
                         source_rgb_sha256='b' * 64 if mismatch else digest)
            return driver.observe(pose, speed, motion_active=False)

        return observe

    return make


@pytest.mark.parametrize('scale', [1., .028, 3.])
def test_replay_brakes_before_the_final_camera_interval(make_driver, scale):
    legacy = make_driver(terminal_approach=False, scale=scale)
    candidate = make_driver(scale=scale)
    # Remaining arc and visual pace from the baseline finish. A replay tests
    # which commands are requested against the same observations.
    frames = [(25.66, 20.89), (23.69, 19.59), (21.60, 18.27), (19.72, 17.41),
              (18.39, 16.85), (17.16, 16.26), (15.89, 16.60), (14.48, 17.68),
              (10.19, 20.52), (7.19, 22.52), (3.70, 23.87), (.84, 24.56)]
    old = [legacy(*frame) for frame in frames]
    new = [candidate(*frame) for frame in frames]

    assert not any(plan.get('terminalBrake') for plan in old)
    assert not any(plan.get('terminalBrake') for plan in new[:7])
    assert new[7]['terminalBrake'] and new[7]['speedAccepted']
    assert new[7]['targetVisualPace'] == pytest.approx(15.42, abs=.05)
    assert new[7]['maxVisualPace'] == old[7]['maxVisualPace'] == 28
    assert 'Space' not in motion_keys(old[7], end_handbrake=True)
    assert motion_keys(new[7], end_handbrake=True) == {'Space'}
    assert old[-1]['pedal'] == new[-1]['pedal'] == 'brake'
    assert old[-1]['targetVisualPace'] == new[-1]['targetVisualPace'] == 0.


@pytest.mark.parametrize('invalid', [
    {'state': 'confirming'}, {'state': 'unknown'}, {'delay': .26, 'elapsed': .3},
    {'mismatch': True}, {'lateral': 11.}, {'wrong_heading': True},
])
def test_terminal_braking_requires_current_qualified_observations(make_driver, invalid):
    observe = make_driver()
    for _ in range(2):
        assert not observe(17., 24.).get('terminalBrake')
    assert observe(17., 24.)['terminalBrake']
    denied = observe(15., 24., **invalid)
    assert denied['phase'] == 'waiting'
    assert denied['pedal'] == 'coast'
    assert not denied.get('terminalBrake')


def test_stationary_recorded_tail_allows_approach_to_the_arrival_radius(make_driver):
    observe = make_driver()
    for _ in range(3):
        stopped_short = observe(3.7, 0.)
    assert stopped_short['phase'] == 'following'
    assert stopped_short['pedal'] == 'throttle'
    assert stopped_short['targetVisualPace'] == 3.

    still_moving = observe(2.9, 1.)
    assert still_moving['targetVisualPace'] == 0.
    assert still_moving['pedal'] == 'brake'
    results = [observe(2.7, 0.) for _ in range(3)]
    assert [plan['phase'] for plan in results] == ['waiting', 'waiting', 'arrived']
    assert results[-1]['reason'] == 'vehicle_camera_trace_end_confirmed'


def test_stopping_past_the_arrival_radius_does_not_complete_the_route(make_driver):
    observe = make_driver()
    for _ in range(3):
        assert observe(5., 0.)['phase'] != 'arrived'
    for _ in range(4):
        plan = observe(-4., 0.)
        assert plan['phase'] == 'waiting'
        assert plan['reason'] == 'vehicle_heading_outside_pursuit_cone'
        assert plan['pedal'] == 'coast'
        assert not plan.get('terminalBrake')
