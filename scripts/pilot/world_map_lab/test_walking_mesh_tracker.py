import math
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np

from scripts.pilot.world_map_lab.walking_mesh_tracker import WalkingMeshTracker, WalkingYawHint


def test_mesh_pose_keeps_absolute_world_coordinates_and_rejects_one_facade():
    tracker = WalkingMeshTracker.__new__(WalkingMeshTracker)
    tracker.camera = np.array([[290, 0, 319.5], [0, 290, 179.5], [0, 0, 1.0]])
    rng = np.random.default_rng(138)
    eye = np.array([551.3, -172.4, 11.7])
    rotation = np.float64([[0, -1, 0], [0, 0, -1], [1, 0, 0]])
    pixel = rng.uniform([30, 25], [610, 320], (240, 2))
    ray = np.column_stack((pixel, np.ones(len(pixel)))) @ np.linalg.inv(tracker.camera).T
    for depth, expect_fix in [
        (rng.uniform(6, 44, len(pixel)), True),
        (np.full(len(pixel), 18.0), False),
    ]:
        world = eye + (ray * depth[:, None]) @ rotation
        answer = tracker._solve(world, pixel, eye + [2.0, -1.0, 0.0])
        if expect_fix:
            pose, points, observations = answer
            assert math.dist(pose["eye"], eye) < 0.01
            assert abs(pose["heading"]) < 0.001
            assert len(points) == len(observations) and len(points) >= 200
        else:
            assert answer is None


def test_old_mesh_anchor_cannot_be_renewed_by_stationary_optical_flow():
    tracker = WalkingMeshTracker.__new__(WalkingMeshTracker)
    tracker.lock = threading.Condition()
    tracker.refresh = None
    tracker.yaw_hint = WalkingYawHint(200)
    now = time.monotonic()
    tracker.track = (None, None, None, None, now, now - 6)
    assert tracker.locate(np.zeros((360, 640), np.uint8)) is None


def test_mesh_tracker_rejects_a_repeated_facade_with_the_wrong_heading(monkeypatch):
    tracker = WalkingMeshTracker.__new__(WalkingMeshTracker)
    tracker.camera = np.array([[340, 0, 319.5], [0, 340, 179.5], [0, 0, 1.0]])
    tracker.lock = threading.Condition()
    tracker.refresh = None
    tracker.yaw_hint = SimpleNamespace(
        observe=lambda *_: None, heading=0.0, confirm=lambda *_: None,
    )
    gray = np.zeros((360, 640), np.uint8)
    pixels = np.array([[20, 20], [50, 50]], np.float32)
    world = np.array([[1, 2, 3], [4, 5, 6]], np.float32)
    prior = dict(eye=[0, 0, 1.55], heading=0)
    stamp = time.monotonic()
    tracker.track = gray, world, pixels, prior, stamp, stamp
    monkeypatch.setattr(cv2, "calcOpticalFlowPyrLK",
                        lambda *_args, **_kwargs: (pixels, np.ones((2, 1)), None))
    tracker._solve = lambda *_: (dict(prior, heading=math.pi, supports=180), world, pixels)
    assert tracker.locate(gray) is None
    tracker._solve = lambda *_: (dict(prior, heading=0.02, supports=60), world, pixels)
    assert tracker.locate(gray)["heading"] == 0.02


def test_yaw_hint_follows_a_camera_turn_only_while_recent():
    focal = 200
    lens = np.array([[focal, 0, 319.5], [0, focal, 179.5], [0, 0, 1]])
    gray = np.random.default_rng(250).integers(0, 256, (360, 640), dtype=np.uint8)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    yaw = 0.22
    c, s = math.cos(yaw), math.sin(yaw)
    rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    rotated = cv2.warpPerspective(gray, lens @ rotation @ np.linalg.inv(lens), (640, 360))
    hint = WalkingYawHint(focal)
    hint.observe(gray, 0.0, 1.0)
    hint.observe(rotated, 0.2)
    assert math.isclose(hint.heading, 1 + yaw, abs_tol=0.025)
    hint.observe(rotated, 1.0)
    assert hint.heading is None


def test_route_turn_uses_rgb_only_for_the_camera_and_expires_on_a_gap():
    from scripts.pilot.world_map_lab.world_walk_trip import WalkTrip
    trip = WalkTrip.__new__(WalkTrip)
    trip.path, trip.camera_turn = object(), None
    image = np.random.default_rng(131).integers(0, 256, (360,640), dtype=np.uint8)
    image = cv2.GaussianBlur(image,(5,5),0)
    fixed = dict(reason="walk_aligning", pose={"heading":1., "focalAt640":201.},
                 lookRadians=.9, stick=[0.,0.])
    missing = dict(reason="position_unknown", pose=None, lookRadians=0., stick=[0.,0.])
    assert trip.continue_camera_turn(image, 10., fixed) is fixed
    lens = np.float64([[201,0,319.5], [0,201,179.5], [0,0,1]])
    c,s = math.cos(.17), math.sin(.17)
    rotated = cv2.warpPerspective(image,lens@np.array([[c,0,s],[0,1,0],[-s,0,c]])@np.linalg.inv(lens),(640,360))
    reply = trip.continue_camera_turn(rotated, 10.2, missing)
    assert reply["reason"] == "walk_turn_tracking" and reply["pose"] is None and reply["stick"] == [0.,0.]
    assert abs(reply["lookRadians"]-.73)<.03
    assert trip.continue_camera_turn(rotated,11.,missing) is missing
