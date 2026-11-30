from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from scripts.pilot.world_map_lab import source_block_locator as source



def test_hip_runtime_loss_reuses_cpu_index_and_disables_future_uploads(monkeypatch):
    backend = source.HipLocalSearch.__new__(source.HipLocalSearch)
    backend.active = True
    cpu = Mock()
    make_cpu = Mock(return_value=cpu)
    monkeypatch.setattr(source, "flann_neighbors", make_cpu)
    rows = np.zeros((8, 128), np.float32)
    index = backend.index(rows)
    monkeypatch.setattr(index, "search", Mock(side_effect=RuntimeError("device lost")))
    query = rows[:2]
    params = {"checks": 64}

    assert index.knnSearch(query, 8, params) is cpu.knnSearch.return_value
    assert index.knnSearch(query, 8, params) is cpu.knnSearch.return_value
    assert not backend.active
    index.search.assert_called_once_with(query, 8)
    make_cpu.assert_called_once_with(rows)
    assert backend.index(rows) is cpu


def test_copied_city_block_needs_evidence_outside_its_placements(tmp_path):
    from scripts.pilot.world_map_lab.source_place_aliases import PlaceAliases

    # Two differently named structures are placed together in both districts.
    path = tmp_path / "instances.npz"
    origins = np.array([[0., 0., 0.], [250., 0., 0.], [12., 0., 0.], [262., 0., 0.]])
    np.savez(path, revision="map", model=[1, 1, 2, 2], positions=origins,
             rotations=[[0, 0, 0, 1]] * 4, low=origins - 2, high=origins + 2)
    aliases = PlaceAliases(path, "map")
    rng = np.random.default_rng(12)
    objects = np.r_[rng.uniform(-1, 1, (18, 3)), origins[2] + rng.uniform(-1, 1, (18, 3))]
    pixels = rng.uniform([0., 0.], [640., 360.], size=(48, 2))
    pose = {"eye": [6., -4., 1.5]}
    other = aliases.competitor(pose, {"world": objects, "pixels": pixels[:36]})
    np.testing.assert_allclose(other, [256., -4., 1.5])
    objects = np.vstack([objects, rng.uniform(20, 30, (12, 3))])
    assert aliases.competitor(pose, {"world": objects, "pixels": pixels}) is None
    pixels[36:42] = [64, 64]
    pixels[42:] = [128, 64]
    other = aliases.competitor(pose, {"world": objects, "pixels": pixels})
    np.testing.assert_allclose(other, [256., -4., 1.5])
    pixels[47] = [192, 64]
    assert aliases.competitor(pose, {"world": objects, "pixels": pixels}) is None


def test_late_result_cannot_supply_an_old_pose_after_media_restart():
    executor = Mock()
    old = Future()
    old.set_running_or_notify_cancel()
    executor.submit.side_effect = [old, Future()]
    index = SimpleNamespace(locate_with_exposure=Mock())
    session = source.FrameSearch(index, executor)
    current = SimpleNamespace(anchor=None, frame=None)
    image = np.zeros((360, 640), np.uint8)
    assert session.observe(image, lambda: image, 10.0, 1.0, current) is None
    old.set_result({"eye": [0, 0, 1.55]})
    assert session.observe(image, lambda: image, 0.01, 1.2, current) is None
    assert executor.submit.call_count == 2
    assert current.anchor is None


def test_excluded_copy_can_only_propose_a_check_for_its_original_frame():
    executor = Mock()
    first, second = Future(), Future()
    executor.submit.side_effect = [first, second]
    session = source.FrameSearch(SimpleNamespace(locate_with_exposure=Mock()), executor)
    track = SimpleNamespace(anchor=None, frame=None)
    frame = np.zeros((360, 640), np.uint8)
    first_callback, later_callback = Mock(), Mock()
    session.observe(frame, lambda: frame, 1., 10., track, on_hypotheses=first_callback)
    proposals = [{"eye": [0, 0, 1.5]}, {"eye": [200, 0, 1.5]}]
    executor.submit.call_args.kwargs["diagnostics"]["copyHypotheses"] = proposals
    first.set_result(None)
    assert session.observe(frame, lambda: frame, 1.2, 10.2, track, on_hypotheses=later_callback) is None
    first_callback.assert_called_once_with(proposals)
    later_callback.assert_not_called()
    assert track.anchor is None and track.frame is None


def test_failed_reprojection_on_latest_frame_emits_no_pose(monkeypatch):
    executor = Mock()
    job = Future()
    second = Future()
    executor.submit.side_effect = [job, second]
    session = source.FrameSearch(SimpleNamespace(locate_with_exposure=Mock()), executor)
    track = SimpleNamespace(anchor=None, frame=None)
    image = np.zeros((360, 640), np.uint8)
    session.observe(image, lambda: image, 2.0, 7.0, track)
    executor.submit.call_args.args[2]["bank"] = SimpleNamespace(site=5)
    job.set_result({"eye": [100., 50., 10.]})
    replay = Mock()
    replay.locate.return_value = None
    monkeypatch.setattr(source, "WalkingReferenceTrack", lambda: replay)
    assert session.observe(image, lambda: image, 2.15, 7.15, track) is None
    replay.locate.assert_called_once_with(image, 7.15)
    assert track.anchor is None and session.preferred == 5
    assert executor.submit.call_args.kwargs["local"] is True


def test_unverified_last_site_is_a_first_frame_proposal_alongside_global_candidates():
    executor = Mock()
    first, second = Future(), Future()
    executor.submit.side_effect = [first, second]
    session = source.FrameSearch(SimpleNamespace(locate_with_exposure=Mock()), executor, prior_site=18)
    frame = np.zeros((360,640), np.uint8)
    track = SimpleNamespace(anchor=None, frame=None)
    assert session.observe(frame, lambda:frame, 1., 10., track) is None
    assert executor.submit.call_args.kwargs["preferred"] == 18 and not executor.submit.call_args.kwargs["local"]
    first.set_result(None)
    assert session.observe(frame, lambda:frame, 1.1, 10.1, track) is None
    assert executor.submit.call_args.kwargs["preferred"] is None and not executor.submit.call_args.kwargs["local"]
    assert track.frame is None


def test_exposure_conflict_preserves_both_hypotheses_without_seeding_a_track():
    first = dict(eye=[1, 2, 3], supports=28)
    second = dict(eye=[14, 2, 3], supports=90)
    index = SimpleNamespace(locate=Mock(side_effect=[first, second]))
    image = np.zeros((360, 640), np.uint8)
    details, points = {}, {"bank": object()}
    result = source.SourceBlockLocator.locate_with_exposure(index, image, points, diagnostics=details)
    assert result is None and points == {}
    assert details["viewHypotheses"] == [second, first]


def test_dark_local_retry_stays_in_verified_neighborhood():
    expected = {"supports": 42}
    index = SimpleNamespace(locate=Mock(side_effect=[None, expected]))
    dark = np.full((360, 640), 75, np.uint8)
    diagnostics, points = {}, {}
    result = source.SourceBlockLocator.locate_with_exposure(
        index, dark, points, diagnostics=diagnostics, preferred=4, local=True,
    )
    assert result is expected
    assert diagnostics["exposureNormalized"] is True
    assert index.locate.call_args.kwargs["local"] is True
    assert index.locate.call_args.kwargs["preferred"] == 4


def test_identical_failed_global_frame_is_not_new_district_evidence():
    index = SimpleNamespace(locate=Mock(return_value=None))
    image = np.full((360, 640), 70, np.uint8)
    history = {}

    def observe(frame, **options):
        diagnostics = {}
        pose = source.SourceBlockLocator.locate_with_exposure(
            index, frame, {}, history=history, diagnostics=diagnostics, **options
        )
        return pose, diagnostics

    assert observe(image)[0] is None
    assert index.locate.call_count == 2
    assert observe(image.copy()) == (None, {"repeatedImage": True})
    assert index.locate.call_count == 2
    changed = image.copy()
    changed[35, 40] += 1
    assert observe(changed)[0] is None
    assert index.locate.call_count == 4
    assert observe(changed, preferred=0)[0] is None
    assert index.locate.call_count == 6
    assert observe(changed)[0] is None
    assert index.locate.call_count == 8


def test_stream_gap_rechecks_fresh_image_against_recent_geometry():
    index = SimpleNamespace(locate_with_exposure=Mock(), aliases=None)
    executor = Mock(side_effect=None)
    executor.submit.side_effect = [Future(), Future(), Future()]
    session = source.FrameSearch(index, executor)
    track = SimpleNamespace(anchor=None, frame=None, seed=Mock())
    bank = object()
    reference = Mock()
    pose = {"eye": [1., 2., 3.]}
    reference.locate_near_verified_view.side_effect = [None, pose]
    session.references.append((100., bank, reference))
    session.last_clock = 7.
    fresh = np.zeros((360, 640), np.uint8)

    assert session.observe(fresh, lambda: fresh, 10., 103., track) is None
    track.seed.assert_not_called()
    assert session.observe(fresh, lambda: fresh, 10.2, 103.2, track) is pose
    track.seed.assert_called_once_with(fresh, bank, pose, {}, 103.2)

    session.reset(keep_references=True)
    assert session.observe(fresh, lambda: fresh, 0.1, 131., track) is None
    assert not session.references
    assert reference.locate_near_verified_view.call_count == 2


def test_walk_resumes_from_latest_verified_image_clock_only():
    from scripts.pilot.world_map_lab.world_walk_trip import WalkTrip

    trip = WalkTrip.__new__(WalkTrip)
    trip.last_media_time, trip.frame_received = 12, 22
    trip.reference_track = SimpleNamespace(frame=(40.3, None, None, None))
    trip.note_survey_frame(30.2, 40.2)
    assert (trip.last_media_time, trip.frame_received) == (12, 22)
    trip.note_survey_frame(30.3, 40.3)
    assert (trip.last_media_time, trip.frame_received) == (30.3, 40.3)
    assert trip.accept_frame_clock(30.4, 40.4)


def test_disputed_archive_fit_can_seed_next_frame_without_authorizing_input():
    from scripts.pilot.world_map_lab.live_destination import track_archive_fix

    # Measured on either side of the first lost frame in the sixth live walk.
    previous = 10, [-2374.589, 75.284, 27.620], .756
    candidate = dict(eye=[-2374.012, 75.391, 27.391], heading=.651, supports=93)
    track = Mock()
    frame = object()
    assert track_archive_fix(track, frame, candidate, {"bank": "geometry"}, previous, 10.065, 50) is None
    track.seed.assert_called_once_with(frame, "geometry", candidate, {}, 50)
    track.reset_mock()
    for bad in [dict(candidate, supports=30), dict(candidate, heading=2.5),
                dict(candidate, eye=[-2380,75.391,27.391])]:
        assert track_archive_fix(track, frame, bad, {"bank": "geometry"}, previous, 10.065, 50) is None
    track.seed.assert_not_called()


def test_camera_directory_sharing_violation_retries_owned_directory(monkeypatch):
    from scripts.pilot.world_map_lab import world_survey_clip as clip

    temp = Mock()
    temp.cleanup.side_effect = [PermissionError(), None]
    worker = Mock()
    monkeypatch.setattr(clip.threading, "Thread", worker)
    monkeypatch.setattr(clip.time, "sleep", lambda delay: None)
    clip.retire_camera_directory(temp)
    worker.return_value.start.assert_called_once()
    worker.call_args.kwargs["target"]()
    assert temp.cleanup.call_count == 2


def test_deferred_recovery_requires_new_geometry_and_discards_old_stream(monkeypatch):
    from concurrent.futures import Future
    from scripts.pilot.world_map_lab import source_block_locator as m

    future = Future()
    executor = Mock()
    executor.submit.return_value = future
    search = m.WalkRecoverySearch(executor)
    reference = Mock()
    monkeypatch.setattr(m, "reference_from_points", lambda *_: reference)
    first, moving, latest = object(), object(), object()
    original = dict(eye=[1, 2, 3])
    verified = dict(eye=[1.1, 2.1, 3])
    fn = Mock()
    assert search.observe(first, 1, 10, fn, {}) == (None, None)
    assert search.observe(moving, 1.1, 10.1, fn, {}) == (None, None)
    assert executor.submit.call_count == 1
    future.set_result((original, "atlas", {"pixels": range(50)}, "regional_map"))
    reference.locate_near_verified_view.side_effect = [None, verified]
    assert search.observe(moving, 1.2, 10.2, fn, {}) == (None, None)
    support = {}
    assert search.observe(latest, 1.3, 10.3, fn, support) == (verified, "regional_map")
    reference.locate_near_verified_view.assert_called_with(latest, inliers=support)
    assert support["bank"] == "atlas"
    assert search.observe(first, .1, 10.4, fn, {}) == (None, None)
    assert search.reference is None
