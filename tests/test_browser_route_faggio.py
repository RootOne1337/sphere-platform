import json
import shutil
import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.browser_route_lab.audit_landmark_spread import image_spread, project_landmarks
from scripts.pilot.browser_route_lab.audit_window_overlap import Window, compare
from scripts.pilot.browser_route_lab.faggio_camera_probe import _SAMPLE
from scripts.pilot.browser_route_lab.faggio_handoff import FaggioHandoff, FrameDescriptors
from scripts.pilot.browser_route_lab.faggio_pedals import AnalogPedals
from scripts.pilot.browser_route_lab.faggio_visual_pace import (
    RecordedHeadingPreview,
    VisualPace,
    VisualPaceFollower,
)
from scripts.pilot.browser_route_lab.follow_faggio import (
    ANALOG_STEERING,
    APPLY_ANALOG_CONTROL,
    RecordedSpeed,
    RecoveryObservationWindow,
    StationaryImageEvidence,
    StationaryPitchProbe,
    browser_clock_origin,
    full_throttle_keys,
    input_blocked_by,
    lab_checkpoint,
    motion_keys,
    reference_source,
    reserve_next_frame,
)
from scripts.pilot.browser_route_lab.follow_world import file_sha
from scripts.pilot.browser_route_lab.road_graph import RoadGraph
from scripts.pilot.browser_route_lab.teach_faggio import shift_lane_interval


def test_lab_checkpoint_uses_the_parent_frame_and_latest_covering_window():
    frames = [{'timestampUs': i * 1_000_000,
               'shareUrl': 'https://samp.directory/ru/tools/world?at=2,3,4&to=5,7,4'}
              for i in range(7)]
    overlaps = [{'firstSharedSeconds': 2.}, {'firstSharedSeconds': 4.}]
    assert lab_checkpoint({'frames': frames}, overlaps, 4) == {
        'frameIndex': 4, 'referenceSeconds': 4., 'window': 2,
        'requestedPlacement': {'at': [2., 3., 4.], 'to': [5., 7., 4.]},
    }
    with pytest.raises(ValueError, match='interior frame'):
        lab_checkpoint({'frames': frames}, overlaps, 6)
    frames[4]['shareUrl'] = 'https://samp.directory/ru/tools/world?at=2,3,4&to=2,3,8'
    with pytest.raises(ValueError, match='usable browser placement'):
        lab_checkpoint({'frames': frames}, overlaps, 4)


def test_teacher_lane_offset_tapers_and_preserves_the_original_path_outside_interval():
    path = np.column_stack((np.arange(201, dtype=float), np.zeros(201)))
    shifted = shift_lane_interval(path, 50., 150., 2.2)
    np.testing.assert_array_equal(shifted[:51], path[:51])
    np.testing.assert_array_equal(shifted[150:], path[150:])
    np.testing.assert_array_equal(shifted[:, 0], path[:, 0])
    assert 0. < shifted[55, 1] < shifted[65, 1] < shifted[100, 1] == 2.2
    assert shifted[51, 1] == pytest.approx(shifted[149, 1])
    assert not path[:, 1].any()


def test_teacher_road_waypoints_resolve_in_order_and_reject_an_immediate_reversal():
    edges = {(0, 2): [0, 1], (2, 4): [2, 3], (2, 1): [4]}
    graph = SimpleNamespace(xyz=np.zeros((5, 3)), to=[1, 2, 3, 4, 1], samples=tuple,
                            path=lambda start, end: edges[start, end])

    assert RoadGraph.through(graph, [0, 2, 4]) == ((0, 1, 2, 3), [0, 1, 2, 3, 4])
    with pytest.raises(ValueError, match='immediate reversal'):
        RoadGraph.through(graph, [0, 2, 1])
    with pytest.raises(ValueError, match='valid road node IDs'):
        RoadGraph.through(graph, [0, 5])


@pytest.mark.parametrize('first,last,lateral', [(0., 20., 1.), (50., 250., 1.), (50., 150., 3.)])
def test_teacher_lane_offset_rejects_unsupported_intervals(first, last, lateral):
    path = np.column_stack((np.arange(201, dtype=float), np.zeros(201)))
    with pytest.raises(ValueError, match='Invalid coastal lane offset'):
        shift_lane_interval(path, first, last, lateral)


def test_map_coverage_counts_only_projected_landmarks_inside_the_mask():
    mask = np.ones((540, 960), dtype=np.uint8)
    mask[270, 580] = 0
    points = np.array([[0., 0., 2.], [1., 0., 2.], [0., 0., -2.], [6., 0., 2.]])
    pixels = project_landmarks(points, np.zeros(3), np.eye(3), (200., 200., 480., 270.), mask)
    np.testing.assert_array_equal(pixels, [[480., 270.]])


def test_map_coverage_distinguishes_many_landmarks_in_a_narrow_strip():
    y = np.linspace(80, 450, 15)
    narrow = np.stack(np.meshgrid(np.linspace(100, 140, 10), y), axis=-1).reshape(-1, 2)
    wide = np.stack(np.meshgrid(np.linspace(100, 700, 10), y), axis=-1).reshape(-1, 2)
    narrow_support, wide_support = image_spread(narrow), image_spread(wide)
    assert narrow_support['projectedLandmarks'] == wide_support['projectedLandmarks'] == 150
    assert narrow_support['columns'] == [150, 0, 0, 0, 0, 0]
    assert not narrow_support['passesProjectedSpread']
    assert not narrow_support['spreadWithoutDensestColumn']
    assert wide_support['passesProjectedSpread']
    assert wide_support['spreadWithoutDensestColumn']
    assert image_spread(np.empty((0, 2)))['trimmedSpanPx'] is None


def test_reserve_pose_preserves_the_received_image_and_projects_onto_the_primary_route():
    from motor_worker.route_confirmation import ConfirmationEvidence
    from motor_worker.route_localization import RoutePose
    from scripts.pilot.browser_route_lab.faggio_reserve import FullFrameReserve

    reserve = object.__new__(FullFrameReserve)
    reserve._confirmation = ConfirmationEvidence()
    reserve._verified_current = []
    reserve.rotation = np.array([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])
    reserve.translation = np.array([4., -1., 0.])
    reserve.scale = 2.
    reserve.primary = SimpleNamespace(
        route=SimpleNamespace(id='canonical', world_revision='primary-world'),
        _nearest=lambda center: (3, float(center[1]), abs(float(center[0]))),
        _project=lambda center, rotation, segment: ((float(center[0]), float(segment)),),
    )
    source = RoutePose('localized', 'verified', 'alternate', 'alternate-world', 'epoch', 7, 1., 1.1,
                       'sha', (960, 540), (2., 1., 0.), tuple(np.eye(3).ravel()), 17, 20., .8, 40)
    mapped = reserve.canonical_pose(source)
    assert (mapped.route_id, mapped.world_revision) == ('canonical', 'primary-world')
    assert (mapped.receiver_sequence, mapped.received_at, mapped.source_rgb_sha256) == (7, 1., 'sha')
    assert (mapped.segment, mapped.progress_units, mapped.cross_track_units) == (3, 3., 2.)
    assert mapped.center == (2., 3., 0.)
    assert mapped.polyline_px == ((2., 3.),)
    np.testing.assert_array_equal(np.reshape(mapped.rotation, (3, 3)), reserve.rotation.T)


def test_reserve_yields_after_two_misses_and_a_primary_gap_does_not_rearm_it():
    miss = SimpleNamespace(state='unknown', reason='route_pose_not_verified')
    gap = SimpleNamespace(state='unknown', reason='route_observation_gap')
    confirming = SimpleNamespace(state='confirming', reason='verified')
    assert reserve_next_frame(miss, 100., used_reserve=False, burst=0, misses=0) == (True, 0, 0)
    assert reserve_next_frame(miss, 100., used_reserve=True, burst=0, misses=0) == (True, 1, 1)
    assert reserve_next_frame(miss, 100., used_reserve=True, burst=1, misses=1) == (False, 2, 2)
    assert reserve_next_frame(gap, 100., used_reserve=False, burst=2, misses=2) == (False, 0, 0)
    assert reserve_next_frame(confirming, 100., used_reserve=True, burst=1, misses=1) == (True, 2, 0)
    assert reserve_next_frame(confirming, 100., used_reserve=True, burst=4, misses=0) == (False, 5, 0)


def test_stationary_probe_is_bounded_and_leaves_moving_vehicle_alone():
    probe = StationaryPitchProbe()
    for moving, waiting, fresh in [(True, True, True), (False, False, True), (False, True, False)]:
        assert probe.next(moving=moving, waiting=waiting, fresh=fresh) == 0
        assert probe.steps == 0
    offset = 0
    for _ in probe.OFFSETS:
        offset += probe.next(moving=False, waiting=True, fresh=True)
        assert abs(offset) <= 12
    assert offset == 0
    assert probe.next(moving=False, waiting=True, fresh=True) == 0


def test_visual_start_can_retry_stationary_probe_without_camera_drift():
    probe = StationaryPitchProbe(sweeps=3)
    for _ in range(3):
        deltas = [probe.next(moving=False, waiting=True, fresh=True) for _ in probe.OFFSETS]
        assert max(abs(np.cumsum(deltas))) == 12
        assert sum(deltas) == 0
    assert probe.next(moving=False, waiting=True, fresh=True) == 0


def test_recovery_probe_needs_sustained_fresh_background_stability():
    stationary = StationaryImageEvidence()
    image = np.full((540, 960, 3), 110, np.uint8)
    changed = np.full_like(image, 125)
    for index, frame in enumerate((image, changed, image, changed)):
        assert not stationary.observe(frame, .5 * index, eligible=True)
    assert not stationary.observe(changed, 1.7, eligible=True)
    assert not stationary.observe(changed, 2., eligible=True)
    assert stationary.observe(changed, 2.5, eligible=True)
    assert not stationary.observe(changed, 2.6, eligible=False)
    assert not stationary.observe(changed, 3., eligible=True)
    assert not stationary.observe(changed, 4., eligible=True)


def test_recovery_keeps_distinct_loss_evidence_across_incomplete_confirmation():
    evidence = RecoveryObservationWindow()

    def observe(at, digest, *, state='unknown', reason='route_pose_not_verified', fresh=True, neutral_wait=True):
        pose = SimpleNamespace(received_at=at, source_rgb_sha256=digest, state=state, reason=reason)
        return evidence.observe(pose, fresh=fresh, neutral_wait=neutral_wait)

    assert observe(1., 'a', reason='route_pose_discontinuity') == 1
    assert observe(1.25, 'b', state='confirming', reason='relative_camera_pose_not_clearance_or_arrival') == 2
    assert observe(1.4, 'b', reason='route_repeated_rgb_not_independent') == 2
    assert observe(1.5, 'a') == 2
    assert observe(1.7, 'c', fresh=False) == 2
    assert observe(2.6, 'd', reason='route_observation_gap') == 1
    assert observe(2.8, 'e', reason='route_repeated_rgb_not_independent') == 0
    assert observe(3., 'f') == 1
    assert observe(3.3, 'g', neutral_wait=False) == 0


def test_speed_reference_is_interpolated_in_source_time():
    reference = RecordedSpeed([dict(seconds=0, speed=0), dict(seconds=1, speed=5),
                               dict(seconds=2, speed=0)])
    assert reference.sample(45000) == pytest.approx(9)
    assert reference.preview(135000, 45000) == 0
    shifted = RecordedSpeed([dict(seconds=4, speed=0), dict(seconds=5, speed=5)], offset=4.)
    assert shifted.sample(45000) == pytest.approx(9)
    ending = RecordedSpeed([dict(seconds=4, speed=9), dict(seconds=8, speed=9)], offset=4., finish=8.)
    assert ending.sample(0) == pytest.approx(32.4)
    assert ending.sample(270000) == 10.
    assert ending.sample(360000) == 4.
    with pytest.raises(ValueError, match='Invalid recorded Faggio speed'):
        RecordedSpeed([dict(seconds=1, speed=0), dict(seconds=1, speed=0)])


def test_speed_filter_removes_a_short_dip_but_keeps_a_sustained_stop():
    steps = [dict(seconds=i / 10, speed=0 if i >= 22 else 1 if i == 10 else 5) for i in range(34)]
    raw = RecordedSpeed(steps)
    filtered = RecordedSpeed(steps, smooth=True)
    assert raw.sample(90000) == pytest.approx(3.6)
    assert filtered.sample(90000) == pytest.approx(18)
    assert filtered.preview(72000, 45000) == pytest.approx(18)
    assert filtered.preview(180000, 45000) == 0
    assert filtered.sample(297000) == 0


@pytest.mark.parametrize(('yaw', 'expected'), [(0., 0.), (.06, .132), (-.06, -.132), (.16, .20), (.4, 0.)])
def test_recorded_heading_preview_uses_signed_bounded_turns(yaw, expected):
    c, s = np.cos(yaw), np.sin(yaw)
    preview = RecordedHeadingPreview([0., 1.], [np.eye(3), [[c, 0., -s], [0., 1., 0.], [s, 0., c]]], 1.)
    assert preview.sample(0.) == pytest.approx(expected)
    assert preview.sample(1.) == pytest.approx(0.)


@pytest.mark.parametrize('direction', [-1., 1.])
def test_recorded_heading_preview_cannot_reverse_live_pursuit(direction):
    yaw = -direction * .16
    c, s = np.cos(yaw), np.sin(yaw)
    preview = RecordedHeadingPreview([0., 1.], [np.eye(3), [[c, 0., -s], [0., 1., 0.], [s, 0., c]]], 1.)
    assert preview.sample(0.) == pytest.approx(-direction * .20)
    for magnitude in (.001, .038, .10):
        assert preview.sample(0., pursuit=direction * magnitude) == pytest.approx(-direction * magnitude / 2)
    assert preview.sample(0., pursuit=0.) == 0.
    assert preview.sample(0., pursuit=-direction * .001) == pytest.approx(-direction * .001)
    assert direction * (direction * .14 + preview.sample(0., pursuit=direction * .14)) >= .08 - 1e-9
    assert preview.sample(0., pursuit=direction * .21) == 0.
    assert preview.sample(0., pursuit=-direction * .21) == pytest.approx(-direction * .20)


def test_visual_throttle_reserve_limits_power_on_weak_qualified_poses():
    floor = VisualPaceFollower.MIN_POSE_INLIERS
    assert VisualPaceFollower.throttle_limit(floor) == pytest.approx(.30)
    assert VisualPaceFollower.throttle_limit(floor + floor // 2) == pytest.approx(.65)
    assert VisualPaceFollower.throttle_limit(floor * 2) == pytest.approx(1.)
    assert VisualPaceFollower.throttle_limit(floor * 4) == pytest.approx(1.)


def test_visual_pace_preserves_recent_distinct_poses_and_ignores_map_scale():
    for scale in (.1, 10.):
        route = SimpleNamespace(source_seconds=(0., 1., 2., 3.),
                                camera_trace=[(scale * second, 0., 0.) for second in range(4)])
        pace = VisualPace(route)
        assert pace.sample(90000) == pytest.approx(20.)
        assert pace.sample(270000) == 0.

        def pose(at):
            return SimpleNamespace(state='localized', reason='', inliers=30,
                                   received_at=at, center=(scale * at, 0., 0.))

        assert pace.observe(pose(0.), .08) is None
        assert pace.observe(pose(.12), .2) is None
        repeated = SimpleNamespace(reason='route_repeated_rgb_not_independent')
        assert pace.observe(repeated, .27) is None
        assert pace.observe(pose(.3), .38) == pytest.approx(20.)
        assert pace.observe(pose(.4), .75) is None
        assert pace.observe(pose(.8), .88) is None


def test_visual_feedback_accepts_only_relative_pace():
    assert VisualPaceFollower._speed({'status': 'accepted', 'speed_kmh': 23}) is None
    assert VisualPaceFollower._speed({'visual_pace': 23.}) == 23.
    assert VisualPaceFollower._speed({'visual_pace': float('nan')}) is None
    assert motion_keys(dict(pedal='brake', steering=0, targetVisualPace=0), end_handbrake=True) == {'Space'}


@pytest.mark.parametrize('changed', [
    None, 'source_geometry_sha256', 'source_capture_sha256', 'profile', 'intrinsics',
    'camera_trace', 'source_seconds', 'source_frame_indices', 'reference_rgb_sha256',
])
def test_native_reference_must_keep_the_same_source_geometry_and_views(changed):
    from scripts.pilot.browser_route_lab.follow_faggio import require_same_reference

    fields = dict(source_capture_sha256='capture', profile='mask', intrinsics=(500., 500., 480., 270.),
                  camera_trace=((0., 0., 0.), (0., 0., 1.)), source_seconds=(0., 1.),
                  source_frame_indices=(0, 24), reference_rgb_sha256=('first', 'last'))
    native = SimpleNamespace(**fields, source_geometry_sha256='geometry')
    sparse = SimpleNamespace(**fields)
    if changed is None:
        require_same_reference(native, sparse, 'geometry')
    else:
        setattr(native, changed, 'different')
        with pytest.raises(ValueError, match='same measured source geometry'):
            require_same_reference(native, sparse, 'geometry')


@pytest.mark.parametrize('reason,inliers,age,recovered', [
    ('route_pose_not_verified', 0, .05, 20.),
    ('relative_camera_pose_not_clearance_or_arrival', 23, .05, 20.),
    ('route_pose_discontinuity', 0, .05, None),
    ('route_pose_not_verified', 0, .27, None),
])
def test_visual_pace_uses_only_verified_centres_across_a_short_miss(reason, inliers, age, recovered):
    route = SimpleNamespace(source_seconds=(0., 1., 2.), camera_trace=[(0., 0., t) for t in range(3)])
    pace = VisualPace(route)

    def sample(at, support=30, state='localized', reason='', center=None):
        return SimpleNamespace(state=state, reason=reason, inliers=support, received_at=at,
                               center=(0., 0., at) if center is None else center)

    pace.observe(sample(0.), .05)
    pace.observe(sample(.125), .175)
    state = 'localized' if inliers else 'unknown'
    assert pace.observe(sample(.25, inliers, state, reason, (5., 0., 5.)), .25 + age) is None
    actual = pace.observe(sample(.375), .425)
    if recovered is None:
        assert actual is None
    else:
        assert actual == pytest.approx(recovered)


def test_road_overlay_uses_the_same_capture_and_report_coordinate_frame(tmp_path):
    pytest.importorskip('av')
    from scripts.pilot.browser_route_lab.render_faggio_video import road_map_layout

    teacher = tmp_path / 'teacher'
    source = tmp_path / 'source'
    teacher.mkdir()
    source.mkdir()
    for directory in (teacher, source):
        (directory / 'capture.json').write_text('{"videoSha256":"capture"}')
    (teacher / 'teacher-progress.json').write_text('{"steps":[{"at":[0,0]},{"at":[0,12]}]}')
    graph = SimpleNamespace(xyz=np.array([[0., 0., 0.], [0., 12., 0.]]),
                            first=np.array([0, 1, 2]), to=np.array([1, 0]))
    drive = {'reference': str(source)}
    route, edges, positions = road_map_layout(drive, [{'at': [0, 12]}, {'at': None}], graph, teacher)
    assert route[0, 1] > route[1, 1]
    np.testing.assert_array_equal(edges, [route])
    np.testing.assert_array_equal(positions[0], route[1])
    assert positions[1] is None
    (teacher / 'capture.json').write_text('{"videoSha256":"wrong"}')
    with pytest.raises(ValueError, match='recording bound to this drive'):
        road_map_layout(drive, [], graph, teacher)


def test_video_status_distinguishes_a_pose_from_a_fresh_following_decision():
    pytest.importorskip('av')
    from scripts.pilot.browser_route_lab.render_faggio_video import decision_status

    row = dict(sourceBrowserMs=1000., pose={'state': 'localized'},
               plan={'phase': 'following', 'speedAccepted': True})
    assert decision_status(row, 1200.) == 'following'
    assert decision_status(row, 1250.) == 'wait'
    assert decision_status({**row, 'rejectedLate': True}, 1200.) == 'wait'
    assert decision_status({**row, 'pose': {'state': 'confirming'}}, 1200.) == 'wait'
    row['plan'] = {'phase': 'waiting', 'speedAccepted': False}
    assert decision_status(row, 1200.) == 'pose'


def test_capture_order_does_not_depend_on_rpc_latency():
    from motor_worker.route_confirmation import ConfirmationEvidence

    page = SimpleNamespace(evaluate=lambda _: 8000.)
    origin = browser_clock_origin(page, clock=lambda: 18.)
    first_host_tick, second_host_tick = 18.04, 18.16
    assert second_host_tick - .14 < first_host_tick - .001  # The former RPC-based estimate regresses.
    votes = ConfirmationEvidence()
    for sequence, observed_ms in ((3, 8020.), (9, 8140.)):
        votes.prepare('same-stream', sequence, origin + observed_ms / 1000)
    assert votes.last_received == pytest.approx(18.14)


def test_steering_changes_do_not_require_dropping_the_accelerator():
    assert motion_keys(dict(pedal='throttle', steering=0)) == {'KeyW'}
    assert motion_keys(dict(pedal='throttle', steering=.2)) == {'KeyW', 'KeyD'}
    assert motion_keys(dict(pedal='brake', steering=-.1)) == {'KeyS', 'KeyA'}
    assert motion_keys(dict(pedal='coast', steering=.04)) == set()
    assert motion_keys(dict(pedal='brake', steering=0, targetSpeedKmh=0), end_handbrake=True) == {'Space'}
    assert motion_keys(dict(pedal='brake', steering=0, targetSpeedKmh=8), end_handbrake=True) == {'KeyS'}
    assert motion_keys(dict(pedal='coast', steering=.2, targetVisualPace=9., terminalBrake=True),
                       end_handbrake=True) == {'Space', 'KeyD'}


def test_highway_stress_requests_native_full_gas_only_for_a_qualified_moving_plan():
    assert full_throttle_keys({'KeyS', 'KeyD'}, 19., qualified=True) == {'KeyW', 'KeyD'}
    assert full_throttle_keys({'Space'}, 0., qualified=True) == {'Space'}
    assert full_throttle_keys(set(), None, qualified=False) == set()


def test_teacher_saves_a_real_boolean_at_the_end_of_a_numpy_lane(tmp_path, monkeypatch):
    import json
    from itertools import count

    from scripts.pilot.browser_route_lab import teach_faggio

    clock = count(0, 500)
    vehicle = dict(health=1000, kmh=0, heading=0.)
    page = SimpleNamespace(url='local',
                           evaluate=lambda script: next(clock) if script == 'performance.now()' else vehicle,
                           keyboard=SimpleNamespace(down=lambda key: None, up=lambda key: None),
                           wait_for_timeout=lambda timeout: None)
    monkeypatch.setattr(teach_faggio.lab, 'read_share', lambda url: dict(at=[0, 0], to=[1, 0]))
    teach = teach_faggio.teacher(tmp_path, road_plan=(np.array([[0., 0.], [5., 0.]]), [1, 2]))
    teach(page, dict(stages=[dict(seconds=8.)]), 0)
    receipt = json.loads((tmp_path / 'teacher-progress.json').read_bytes())
    assert receipt['steps'][-1]['stopped'] is True


def test_analog_pedals_coast_before_cap_and_brake_above_it():
    pedals = AnalogPedals(25)
    assert pedals.demand(25, 18, 0., qualified=True) > 0
    assert pedals.demand(25, 21, .2, qualified=True) > 0
    assert pedals.demand(25, 24, .4, qualified=True) == 0.
    assert pedals.demand(25, 25, .6, qualified=True) == 0.
    assert pedals.demand(25, 26, .8, qualified=True) < 0.
    assert pedals.demand(25, 23, 1., qualified=False) == 0.
    assert pedals.demand(25, 24, 1.2, qualified=True) > 0.


def test_coast_first_waits_for_persistent_minor_overspeed_and_brakes_for_a_turn():
    pedals = AnalogPedals(25, coast_first=True)
    assert pedals.demand(25, 21, 0., qualified=True) > 0.
    assert pedals.demand(25, 26, .2, qualified=True) == 0.
    assert pedals.demand(25, 26, .4, qualified=True) == 0.
    assert pedals.demand(25, 26, .6, qualified=True) < 0.
    assert pedals.demand(25, 26, .8, qualified=False) == 0.
    assert pedals.demand(25, 26, 1., qualified=True) == 0.
    assert pedals.demand(25, 28, 1.2, qualified=True) < 0.
    assert pedals.demand(18, 23, 1.4, qualified=True) < 0.
    assert pedals.demand(18, 20, 1.6, qualified=True) < 0.
    assert pedals.demand(18, 19, 1.8, qualified=True) == 0.


def test_visual_coast_brakes_briefly_and_waits_for_new_pace_evidence():
    pedals = AnalogPedals(28, coast_first=True, visual_pace=True)
    assert pedals.demand(24, 24, 0., qualified=True) > .09
    assert 0. <= pedals.demand(24, 27, .2, qualified=True) < .09
    assert pedals.demand(18, 27, .3, qualified=True) == -.16
    assert pedals.demand(18, 27, .46, qualified=True) == -.16
    assert pedals.demand(18, 27, .54, qualified=True) == 0.
    assert pedals.demand(18, 27, .75, qualified=True) == 0.
    assert pedals.demand(18, 17, .9, qualified=True) > .09
    assert pedals.demand(18, 27, 1., qualified=False) == 0.
    assert pedals.demand(0, 27, 1.2, qualified=True) == 0.  # Terminal handbrake is separate.


def test_smooth_visual_pedals_hold_throttle_across_pace_noise_and_release_on_loss():
    old = AnalogPedals(28, coast_first=True, visual_pace=True)
    smooth = AnalogPedals(28, coast_first=True, visual_pace=True, smooth_visual=True)
    speeds = [18., 21., 24., 20., 23., 21., 25., 22.] * 4
    old_commands = [old.demand(22., speed, i / 8, qualified=True) for i, speed in enumerate(speeds)]
    commands = [smooth.demand(22., speed, i / 8, qualified=True) for i, speed in enumerate(speeds)]
    assert min(commands[5:]) >= .09
    assert sum(abs(b - a) for a, b in zip(commands, commands[1:])) < (
        .5 * sum(abs(b - a) for a, b in zip(old_commands, old_commands[1:])))
    assert smooth.demand(22., 28., 4., qualified=True) == 0.
    assert smooth.demand(22., 19., 4.125, qualified=False) == 0.
    assert smooth.demand(22., 19., 4.25, qualified=True) == 0.


def test_smooth_visual_pedals_lift_for_turn_and_preserve_braking_authority():
    pedals = AnalogPedals(28, coast_first=True, visual_pace=True, smooth_visual=True)
    for i in range(8):
        demand = pedals.demand(24., 24., i / 8, qualified=True)
    assert demand > .09
    assert pedals.demand(12., 24., 1., qualified=True) < 0.
    assert pedals.demand(0., 24., 1.125, qualified=True) == 0.


def test_overlap_descriptors_are_reused_only_in_one_tick():
    shared = FrameDescriptors()
    points = object()
    assert shared.get(lambda: points) == (points, False)
    assert shared.get(lambda: pytest.fail('same frame was extracted twice')) == (points, True)
    next_frame = object()
    assert FrameDescriptors().get(lambda: next_frame) == (next_frame, False)


def test_handoff_can_wait_briefly_for_independent_confirmation_after_discontinuity():
    gate = FaggioHandoff(dict(passed=True, firstSharedSeconds=20., lastSharedSeconds=30.,
                             nextToPrevious=dict(rotation=np.eye(3), translation=[0., 0., 0.], scale=1.),
                             previousReferenceStep=.5))
    stopped = dict(phase='stopped', reason='vehicle_progress_discontinuity')
    assert not gate.hold_for_transition(stopped, None, 1.)
    assert not gate.hold_for_transition(stopped, 20.25, 2.)
    assert not gate.hold_for_transition(dict(stopped, reason='vehicle_time_limit'), 25., 3.)
    assert gate.hold_for_transition(stopped, 25., 4.)
    assert gate.hold_for_transition(stopped, None, 4.5)
    assert not gate.hold_for_transition(stopped, 25., 4.75)
    assert not gate.hold_for_transition(stopped, 25., 5.)


@pytest.mark.parametrize(('age_ms', 'pose', 'phase', 'speed_ok', 'overlap_exhausted', 'expected'), [
    (250, 'lost', 'stopped', False, True, 'overlap_exhausted'),
    (250, 'localized', 'following', True, False, 'source_age'),
    (-1, 'localized', 'following', True, False, 'source_age'),
    (float('nan'), 'localized', 'following', True, False, 'source_age'),
    (0, 'confirming', 'following', True, False, 'pose'),
    (0, 'localized', 'stopped', True, False, 'plan'),
    (0, 'localized', 'following', False, False, 'speed'),
    (249.9, 'localized', 'following', True, False, None),
])
def test_host_input_gate_reports_first_blocker(age_ms, pose, phase, speed_ok, overlap_exhausted, expected):
    plan = dict(phase=phase, speedAccepted=speed_ok)
    assert input_blocked_by(SimpleNamespace(state=pose), plan, age_ms, overlap_exhausted=overlap_exhausted) == expected


def test_stationary_camera_probe_requires_fresh_frame_and_neutral_vehicle():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is needed to execute the camera probe adapter')
    script = r'''
const assert = require('node:assert/strict');
const canvas = {};
const body = {mode:'drive', at:[10,20,3], car:{id:'l1', kmh:0, heading:1.3, move:[0,0,0], health:1000}};
const pad = {latchedSteeringAxis:0, latchedPedalDemand:0, smoothedPedalState:0};
const request = {after:4, dx:-24, dy:0, frameAt:100, baseline:{at:[10,20,3], id:'l1', heading:1.3}};
let now = 120, keys = [], events = [];
globalThis.performance = {now:() => now};
globalThis.window = {__world:{state:() => body}};
globalThis.sphereFaggioAnalogStatus = () => pad;
globalThis.sphereFlightLease = {poll:() => ({held:keys})};
globalThis.sphereLiveObserver = {jpeg:async after => ({sequence:after+1})};
globalThis.document = {pointerLockElement:canvas, querySelector:() => canvas, dispatchEvent:e => events.push(e)};
globalThis.MouseEvent = class {constructor(type, payload) {Object.assign(this, {type,...payload});}};
const sample = (''' + _SAMPLE + r''');
(async () => {
  assert.equal((await sample({...request, dx:0})).frame.sequence, 5);
  assert.equal((await sample(request)).sentAt, 120);
  assert.deepEqual(events.map(e => [e.movementX,e.movementY]), [[-24,0]]);
  now=350;
  assert.equal((await sample(request)).aborted, 'source_age');
  now=120;
  for (const [obj,key,invalid,reset] of [
      [body.car,'move',[.02,0,0],[0,0,0]], [body.car,'kmh',1,0],
      [body,'at',[10.06,20,3],[10,20,3]], [body.car,'heading',1.31,1.3],
      [body.car,'id','other','l1'], [pad,'latchedSteeringAxis',.2,0],
      [pad,'latchedPedalDemand',.2,0], [pad,'smoothedPedalState',.2,0],
      [document,'pointerLockElement',{},canvas]]) {
    obj[key]=invalid;
    assert.equal((await sample(request)).aborted, 'stationary_neutral_state_unconfirmed');
    obj[key]=reset;
  }
  keys=['KeyW'];
  assert.equal((await sample(request)).aborted, 'stationary_neutral_state_unconfirmed');
  assert.equal(events.length, 1);
})().catch(error => {console.error(error); process.exitCode=1;});
'''
    result = subprocess.run([node, '-e', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_browser_analog_ack_distinguishes_source_age_lease_and_engine_poll():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is needed to execute the native axis adapter')
    script = r'''
const assert = require('node:assert/strict');
let now = 140;
let car = {kmh:2, health:1000};
globalThis.window = globalThis;
globalThis.dispatchEvent = () => {};
globalThis.document = {pointerLockElement:{}};
globalThis.performance = {now:() => now};
globalThis.sphereLiveObserver = {status:() => ({ageMs:5})};
globalThis.__world = {state:() => ({car})};
globalThis.sphereFlightLease = {apply:keys => ({held:keys, events:[], nowMs:now})};
Object.defineProperty(globalThis, 'navigator', {value:{}, configurable:true, writable:true});
(''' + ANALOG_STEERING + r''')();
const apply = (''' + APPLY_ANALOG_CONTROL + r''');
const sourceAt = 100;
const input = ['KeyW'];
const accepted = apply([input, .5, .7, false, sourceAt, true, true]);
const status = accepted.analogAcknowledgement;
assert.deepEqual(accepted.held, input);
assert.equal(status.checkedAtMs, 140);
assert.equal(status.acknowledgedAtMs, 140);
assert.equal(status.sourceAgeMs, 40);
assert.equal(status.blockedBy, null);
assert.equal(status.latestSourceAgeMs, 5);
assert.equal(status.pointerLocked, true);
assert.equal(status.leaseDeadlineMs, 390);
assert.ok(status.leaseDeadlineMs > sourceAt + 250);
assert.equal(status.latchedPedalDemand, .7);
assert.equal(status.smoothedPedalState, 0);
assert.equal(sphereFaggioPedalState(), 0);

const reserve = apply([[], .5, .7, false, sourceAt, true, true, true]);
assert.equal(reserve.analogAcknowledgement.leaseDeadlineMs, 350);
now = 349;
assert.notEqual(navigator.getGamepads()[0].axes[0], 0);
now = 350;
assert.equal(navigator.getGamepads()[0].axes[0], 0);
const late = apply([input, .5, .7, false, sourceAt, true, true]);
assert.deepEqual(late.held, []);
assert.equal(late.rejectedLate, true);
assert.equal(late.analogAcknowledgement.blockedBy, 'source_age');
assert.equal(late.analogAcknowledgement.latchedPedalDemand, 0);
now = 360;
car = null;
const lost = apply([input, .5, .7, false, 350, true, true]);
assert.deepEqual(lost.held, []);
assert.equal(lost.vehicleLost, true);
assert.equal(lost.analogAcknowledgement.blockedBy, 'vehicle_missing');
assert.equal(lost.analogAcknowledgement.latchedSteeringAxis, 0);
'''
    result = subprocess.run([node, '-e', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_native_analog_axis_neutralizes_on_expiry_stale_frames_and_pointer_unlock():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is needed to execute the native axis adapter')
    script = r'''
const assert = require('node:assert/strict');
let now=0, age=0;
Object.defineProperty(globalThis, 'navigator', {value:{}, configurable:true, writable:true});
globalThis.window={dispatchEvent(){}};
globalThis.document={pointerLockElement:{}};
globalThis.performance={now:()=>now};
globalThis.sphereLiveObserver={status:()=>({ageMs:age})};
(''' + ANALOG_STEERING + r''')();
const axis=()=>navigator.getGamepads()[0].axes[0];
window.sphereFaggioSteering(.75);
assert.ok(Math.abs(axis() - .79) < .000001);
now=250;
assert.equal(axis(),0);
window.sphereFaggioSteering(-.75);
age=250;
assert.equal(axis(),0);
age=1;
assert.ok(Math.abs(axis() + .79) < .000001);
document.pointerLockElement=null;
assert.equal(axis(),0);
assert.throws(()=>window.sphereFaggioSteering(1.01), /Invalid lab steering/);
document.pointerLockElement={};
window.sphereFaggioSteering(0);
window.sphereFaggioPedals(.8, false);
const triggers=()=>navigator.getGamepads()[0].buttons.slice(6,8).map(button=>button.value);
now+=20;
assert.deepEqual(triggers(),[0,0]);
now+=40;
assert.ok(triggers()[1] > 0);
assert.equal(triggers()[0],0);
window.sphereFaggioPedals(-.8, false);
now+=50;
assert.deepEqual(triggers(),[0,0]);
now+=40;
assert.ok(triggers()[0] > 0);
assert.equal(triggers()[1],0);
now=500;
assert.deepEqual(triggers(),[0,0]);
globalThis.navigator={};
(''' + ANALOG_STEERING + r''')(true);
window.sphereFaggioSteering(0);
window.sphereFaggioPedals(-.16, false);
now+=50;
assert.ok(triggers()[0] > 0);
window.sphereFaggioPedals(0, false);
assert.deepEqual(triggers(),[0,0]);
'''
    result = subprocess.run([node, '-e', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_first_slice_requires_its_own_parent_and_binds_the_source_end(tmp_path):
    parent = tmp_path / 'parent'
    segment = tmp_path / 'segment'
    parent.mkdir()
    segment.mkdir()
    original = dict(videoSha256='a'*64, frames=[dict(timestampUs=n) for n in (2500, 42500, 82500)])
    parent_receipt = parent / 'capture.json'
    parent_receipt.write_text(json.dumps(original))
    partition = dict(sourceCaptureReceiptSha256=file_sha(parent_receipt), sourceVideoSha256='a'*64,
                     firstFrameIndex=0, lastFrameIndex=1, firstTimestampUs=2500, lastTimestampUs=42500)
    slice_receipt = segment / 'capture.json'
    first = dict(captureSlice=partition, frames=[dict(timestampUs=n) for n in (0, 40000)])
    slice_receipt.write_text(json.dumps(first))
    assert reference_source(segment, parent) == (original, parent, .04)
    with pytest.raises(ValueError, match='Only the first slice'):
        reference_source(segment, None)
    partition['lastTimestampUs'] += 1
    slice_receipt.write_text(json.dumps(first))
    with pytest.raises(ValueError, match='does not match'):
        reference_source(segment, parent)


def test_visual_slice_checks_source_bytes_and_uses_its_own_start(tmp_path):
    parent, segment = tmp_path / 'parent', tmp_path / 'segment'
    parent.mkdir()
    segment.mkdir()
    parent_video, slice_video = parent / 'video.h264', segment / 'video.h264'
    parent_video.write_bytes(b'aabbbccccddddd')
    slice_video.write_bytes(b'bbbcccc')
    shared = dict(schema='sphere-public-browser-world-capture-v1', scope='samp-directory-solo-world',
                  width=960, height=540, fps=24, view='faggio-first-person', canvasFraming='fit',
                  sourceWidth=1230, sourceHeight=560, conditions=dict(requested=dict(hour=12)))
    original = dict(shared, videoSha256=file_sha(parent_video),
                    scenario=dict(conditions=dict(hour=12), at=[0, 0, 0], to=[3, 4, 5]),
                    frames=[dict(timestampUs=40_000 * i, observedMs=40. * i, bytes=i + 2, key=i < 2)
                            for i in range(4)])
    original['frames'][1]['shareUrl'] = 'https://samp.directory/ru/tools/world?at=2,5,8&to=7,11,9&m=w'
    (parent / 'capture.json').write_text(json.dumps(original))
    partition = dict(sourceCaptureReceiptSha256=file_sha(parent / 'capture.json'),
                     sourceVideoSha256=file_sha(parent_video), firstFrameIndex=1, lastFrameIndex=2,
                     firstTimestampUs=40_000, lastTimestampUs=80_000)
    sliced = dict(shared, captureSlice=partition, videoSha256=file_sha(slice_video),
                  frames=[dict(frame, timestampUs=frame['timestampUs'] - 40_000)
                          for frame in original['frames'][1:3]])
    (segment / 'capture.json').write_text(json.dumps(sliced))

    with pytest.raises(ValueError, match='Only the first slice'):
        reference_source(segment, parent)
    receipt, source, duration = reference_source(segment, parent, visual_slice=True)
    assert (source, duration) == (parent, .04)
    assert receipt['scenario'] == dict(conditions=dict(hour=12), at=[2., 5., 8.], to=[7., 11., 9.])

    slice_video.write_bytes(b'cccbbbb')
    sliced['videoSha256'] = file_sha(slice_video)
    (segment / 'capture.json').write_text(json.dumps(sliced))
    with pytest.raises(ValueError, match='slice bytes do not match'):
        reference_source(segment, parent, visual_slice=True)


def test_overlap_checks_held_out_views_and_handoff_checks_live_frames(tmp_path):
    def window(name, first, last, points, rotations):
        route = SimpleNamespace(camera_trace=points, reference_rgb_sha256=list(range(first, last + 1)))
        return Window(tmp_path / name, route, rotations, {i: i - first for i in range(first, last + 1)},
                      first, last, name)

    trace = np.array([(i, i % 3, 0.) for i in range(23)])
    rotation = np.array([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])
    previous = window('a', 0, 14, trace[:15], np.repeat(np.eye(3)[None], 15, axis=0))
    shifted = (trace[4:] - [6., 8., 2.]) @ rotation / 2
    upcoming = window('b', 4, 22, shifted, np.repeat(rotation[None], len(shifted), axis=0))
    frames = [{'timestampUs': i * 500_000} for i in range(len(trace))]
    overlap = compare(previous, upcoming, frames)
    assert overlap['passed'] and overlap['heldOutViews'] == 4
    assert overlap['nextToPrevious']['scale'] == pytest.approx(2.)
    assert overlap['centerP95ReferenceSteps'] < 1e-8

    gate = FaggioHandoff(overlap)
    assert not gate.can_warm_primary(None)
    assert not gate.can_warm_primary(gate.first - 1.501)
    assert gate.can_warm_primary(gate.first - 1.5)
    assert gate.can_warm_primary(gate.first)
    assert not gate.can_warm_primary(gate.last - .5)
    plan = dict(phase='following', speedAccepted=True)

    def observe(seq, now, age=150, digest=None, center=shifted[3], source_seconds=3.5, next_plan=plan):
        a = SimpleNamespace(center=trace[7], rotation=np.eye(3), receiver_sequence=seq,
                            received_at=now, source_rgb_sha256=str(seq))
        b = SimpleNamespace(center=center, rotation=rotation, receiver_sequence=seq,
                            source_rgb_sha256=digest or str(seq))
        return gate.observe(a, b, source_seconds, source_seconds, age, next_plan)

    assert observe(1, 1.) is None
    assert observe(1, 1.1) is None
    assert observe(2, 1.2, digest='different-image') is None
    assert observe(3, 1.4) is None
    assert observe(4, 1.6, age=250) is None
    assert observe(5, 1.8) is None
    assert observe(6, 2., center=shifted[3] + [30, 0, 0]) is None
    assert observe(7, 2.2) is None
    assert observe(8, 2.4)['positionDifference'] < 1e-8
    assert observe(9, 2.6, source_seconds=overlap['firstSharedSeconds'] - .01) is None
    assert observe(10, 2.8, source_seconds=overlap['firstSharedSeconds']) is None
    assert observe(11, 3., source_seconds=overlap['firstSharedSeconds'] + .1)
    waiting = dict(phase='waiting', speedAccepted=False)
    assert observe(12, 3.2, age=250) is None
    assert observe(13, 3.4, next_plan=waiting) is None
    assert observe(14, 3.6, next_plan=waiting) is None
    assert observe(15, 3.8)['positionDifference'] < 1e-8

    shifted[1] += [30, 0, 0]
    assert compare(previous, upcoming, frames)['reason'] == 'overlap_alignment_disagrees'


@pytest.mark.parametrize(('deformed', 'sample_us'), [('beginning', 500_000), ('end', 500_000), ('end', 800_000)])
def test_handoff_can_restrict_an_inconsistent_overlap_to_a_verified_edge(tmp_path, deformed, sample_us):
    def window(name, first, last, centers):
        hashes = list(range(first, last + 1))
        route = SimpleNamespace(camera_trace=centers, reference_rgb_sha256=hashes)
        rotations = np.repeat(np.eye(3)[None], len(hashes), axis=0)
        return Window(tmp_path / name, route, rotations, {i: i - first for i in hashes}, first, last, name)

    trace = np.array([(float(i), 0., 0.) for i in range(36)])
    shifted = trace[5:].copy()
    if deformed == 'beginning':
        shifted[:8, 2] = 10.
        interval, bounds = 'late_overlap', (9., 14.5)
    else:
        shifted[17:, 2] = 10.
        interval = 'early_overlap'
        bounds = (2.5, 8.) if sample_us == 500_000 else (4., 10.4)
    previous = window('a', 0, 29, trace[:30])
    upcoming = window('b', 5, 35, shifted)
    frames = [{'timestampUs': i * sample_us} for i in range(len(trace))]
    overlap = compare(previous, upcoming, frames)
    assert overlap['passed'] and overlap['qualificationInterval'] == interval
    assert (overlap['firstSharedSeconds'], overlap['lastSharedSeconds']) == bounds
    assert not overlap['fullOverlap']['passed']


def test_can_choose_the_earlier_verified_edge_before_a_bad_middle(tmp_path):
    def window(name, first, last, centers):
        ids = list(range(first, last + 1))
        route = SimpleNamespace(camera_trace=centers, reference_rgb_sha256=ids)
        rotations = np.repeat(np.eye(3)[None], len(ids), axis=0)
        return Window(tmp_path / name, route, rotations, {i: i - first for i in ids}, first, last, name)

    trace = np.array([(float(i), 0., 0.) for i in range(51)])
    shifted = trace[5:].copy()
    shifted[13:21, 2] = 20.
    outgoing = window('outgoing', 0, 39, trace[:40])
    incoming = window('incoming', 5, 50, shifted)
    frames = [{'timestampUs': i * 500_000} for i in range(len(trace))]

    late = compare(outgoing, incoming, frames)
    early = compare(outgoing, incoming, frames, prefer_early=True)
    assert late['passed'] and late['qualificationInterval'] == 'late_overlap'
    assert early['passed'] and early['qualificationInterval'] == 'early_overlap'
    assert early['lastSharedSeconds'] < late['firstSharedSeconds']
    assert early['fullOverlap'] == late['fullOverlap'] and not early['fullOverlap']['passed']
