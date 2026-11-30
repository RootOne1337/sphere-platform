import json
import math
import time
from concurrent.futures import Future
from types import SimpleNamespace

import cv2
import numpy as np

from scripts.pilot.world_map_lab import walking_mesh_tracker, world_scene_acquisition
from scripts.pilot.world_map_lab.walk_recovery import WalkingRecovery
from scripts.pilot.world_map_lab.world_scene_acquisition import RecentWalkProbe


def test_scene_change_discards_inflight_map_even_if_old_fix_is_good(tmp_path):
    recovery = WalkingRecovery({}, "unused", tmp_path, tmp_path, "test")
    try:
        recovery.pending = Future()
        recovery.samples.append(("old view", b"jpeg"))
        recovery.invalidate()
        recovery.pending.set_result((tmp_path, {"eye": [10, 20, 3]}))
        assert recovery.observe(np.zeros((36, 64, 3), np.uint8), None, scene_changed=True) is None
        assert recovery.pending is None and not recovery.samples
    finally:
        recovery.close()


def test_recent_walk_hint_requires_matching_revision_and_fresh_timestamp(tmp_path):
    p = tmp_path / "recent-walk-fix.json"
    row = dict(revision="test", capturedUnix=time.time(), pose=dict(eye=[4, 2, 8], heading=0.3))
    p.write_text(json.dumps(row))
    assert RecentWalkProbe(tmp_path, "test").seed == row["pose"]
    assert RecentWalkProbe(tmp_path, "other").seed is None
    row["capturedUnix"] -= 1400
    p.write_text(json.dumps(row))
    assert RecentWalkProbe(tmp_path, "test").observe(b"", b"", {}, None) is None


def test_recovery_rotates_camera_around_player_and_checks_projected_candidate(tmp_path):
    probe = RecentWalkProbe(tmp_path, "test")
    probe.remember(dict(eye=[12, 10, 2], heading=0))
    probe.project_actor = lambda pose: pose.get("projected", {"eye": [10, 10, 0]})
    start, accepts = probe.recovery_view(math.pi / 2)
    assert start["eye"] == [10, 12, 2]
    assert accepts({"projected": {"eye": [10.6, 10.3, 0]}})
    assert not accepts({"projected": {"eye": [12, 10, 0]}})
    assert not accepts({"projected": None})


def test_recent_walk_refresh_uses_pose_calibration_before_loss(tmp_path, monkeypatch):
    trackers = []

    class Tracker:
        def __init__(self, config, planner):
            self.focal = config["focalAt640"]
            self.ready = SimpleNamespace(is_set=lambda: True)
            self.closed, self.failed = False, False
            self.last_submit = float("-inf")
            self.submitted = []
            self.bearings = []
            trackers.append(self)

        def note_fix(self, gray, pose, now):
            self.bearings.append(pose["heading"])

        def submit(self, image, pose):
            self.submitted.append((image.shape, pose))
            self.last_submit = time.monotonic()

        def close(self):
            self.closed = True

    monkeypatch.setattr(walking_mesh_tracker, "WalkingMeshTracker", Tracker)
    monkeypatch.setattr(world_scene_acquisition.threading, "Timer",
                        lambda *args: SimpleNamespace(start=lambda: None))
    probe = RecentWalkProbe(tmp_path, "test")
    gray = np.zeros((36, 64), np.uint8)
    frame = cv2.imencode(".jpg", gray)[1].tobytes()
    pose = dict(eye=[4, 2, 8], heading=0.3, pitch=-0.21, focalAt640=340.0)
    road = SimpleNamespace(base="local")

    probe.refresh_from_fix(frame, gray, {"focalAt640": 200.0}, road, pose)
    probe.refresh_from_fix(frame, gray, {"focalAt640": 200.0}, road, pose)
    assert len(trackers) == 1
    assert trackers[0].focal == 340.0
    assert trackers[0].submitted == [((36, 64, 3), pose)]
    assert trackers[0].bearings == [0.3, 0.3]
    assert probe.surface is None

    probe.refresh_from_fix(frame, gray, {"focalAt640": 200.0}, road, dict(pose, focalAt640=200.0))
    assert trackers[0].closed and trackers[1].focal == 200.0


def test_active_search_keeps_loading_renderer_and_queues_first_verified_frame(tmp_path):
    probe = RecentWalkProbe(tmp_path, "map")
    queued = []
    clock = time.monotonic()
    tracker = SimpleNamespace(failed=None, closed=False, ready=SimpleNamespace(is_set=lambda: False),
                              last_submit=-math.inf, note_fix=lambda *_: None,
                              submit=lambda image, pose: queued.append((image, pose)))
    probe.tracker, probe.tracker_focal, probe.deadline = tracker, 201., clock + 1
    cfg = {"focalAt640": 201.}
    for delta in (0, 12, 24, 36, 48, 60):
        probe.keep_warm(cfg, None, 201., clock + delta)
        assert probe.tracker is tracker and probe.deadline >= clock + delta + 18
    gray = np.full((36, 64), 78, np.uint8)
    pose = dict(eye=[1,2,3], heading=.4, focalAt640=201.)
    probe.refresh_from_fix(cv2.imencode(".jpg", gray)[1].tobytes(), gray, cfg, None, pose)
    assert len(queued) == 1 and queued[0][1] == pose
    assert np.all(queued[0][0] == 78)


def test_recent_walk_uses_the_current_jpeg_for_both_tracking_branches(tmp_path, monkeypatch):
    probe = RecentWalkProbe(tmp_path, "test")
    pose = dict(eye=[4, 2, 8], heading=0.3, supports=36)
    probe.remember(pose)
    probe.project_actor = lambda p: p
    gray = np.full((36, 64), 67, np.uint8)
    raw = cv2.imencode(".jpg", gray)[1].tobytes()
    frames = []
    options = []

    def submit(frame, candidate, **kwargs):
        frames.append(frame)
        options.append((candidate, kwargs.get("recover_actor")))

    tracker = SimpleNamespace(last_submit=-math.inf, locate=lambda *_args, **_kw: pose,
                              submit=submit, heading_suggestion=lambda: 0.8)
    monkeypatch.setattr(probe, "_tracker_for_seed", lambda *_: tracker)
    assert probe.observe(raw, gray, {}, None) == pose
    tracker.locate = lambda *_args, **_kw: None
    assert probe.observe(raw, gray, {}, None) is None
    assert len(frames) == 2
    assert all(frame.shape == (36, 64, 3) and np.all(frame == 67) for frame in frames)
    assert options[0] == (pose, None)
    assert options[1][0]["heading"] == 0.8 and options[1][1] is not None


def test_recent_walk_checks_both_bearings_when_a_live_turn_loses_yaw(tmp_path, monkeypatch):
    probe = RecentWalkProbe(tmp_path, "test")
    pose = dict(eye=[4, 2, 8], heading=0.3)
    probe.remember(pose)
    gray = np.full((36, 64), 67, np.uint8)
    raw = cv2.imencode(".jpg", gray)[1].tobytes()
    observed = []
    tracker = SimpleNamespace(
        last_submit=-math.inf, locate=lambda *_args, **_kw: None,
        submit=lambda _frame, candidate, **_kw: observed.append(candidate["heading"]),
        heading_suggestion=lambda: None,
    )
    monkeypatch.setattr(probe, "_tracker_for_seed", lambda *_: tracker)
    assert probe.observe(raw, gray, {}, None, recovery_anchor=[44, 2, 8]) is None
    assert observed == []
    assert probe.observe(raw, gray, {}, None, recovery_anchor=pose["eye"]) is None
    assert probe.observe(raw, gray, {}, None, recovery_anchor=pose["eye"]) is None
    assert np.allclose(observed, [1.0, -0.4])
    probe.remember(pose, seconds=60, recheck_live_heading=True)
    assert probe.observe(raw, gray, {}, None) is None
    assert np.allclose(observed, [1.0, -0.4, 1.0])


def test_recent_walk_tracker_retires_only_after_idle_deadline(tmp_path, monkeypatch):
    calls = []
    def timer(delay, callback):
        calls.append((delay, callback))
        return SimpleNamespace(start=lambda: None)

    monkeypatch.setattr(world_scene_acquisition.threading, "Timer", timer)
    probe = RecentWalkProbe(tmp_path, "test")
    closed = []
    probe.tracker = SimpleNamespace(close=lambda: closed.append(True))
    probe.deadline = time.monotonic() + 15
    probe._schedule_idle_close(probe.tracker, 1)
    calls[-1][1]()
    assert not closed and 10 < calls[-1][0] <= 15
    probe.deadline = time.monotonic() - 1
    calls[-1][1]()
    assert closed == [True]
