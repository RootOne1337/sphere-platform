"""Course projection and guarded, short trial tests. No device or APK required."""

from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.black_russia_course import Course, run_course, stride
from scripts.pilot.black_russia_radar import Uncertain


@pytest.mark.parametrize(
    "p",
    [
        [[0, 0], [0, 0]],
        [[1, 2], [3, 4]],
        [[1, 2], [400, 400]],
        [[0, 0], [float("inf"), 1]],
        [[-4000, 0], [-4000, 8]],
        [[1], [2]],
        [[0, 0], [1, 1], [9, float("nan")]],
    ],
)
def test_bad_path(p):
    with pytest.raises(Uncertain):
        Course(p)


def test_progress_limited_to_nearby_leg_not_future_return():
    path = Course([[0, 0], [10, 0], [10, 0], [25, 0], [25, 2], [0, 2]])
    assert path.length == 52.0
    assert path.project((6, 1.8), 4.0, 6.0).along == pytest.approx(6)
    assert path.project((6, 1.8), 43.0, 6.0).along == pytest.approx(46)
    with pytest.raises(Uncertain, match="outside_corridor"):
        path.project((18, 0), 0, 4)
    with pytest.raises(Uncertain, match="bad_progress"):
        path.project((18, 0), 0, 26)


def test_vehicle_profile_extends_only_total_distance():
    points = [[i, 0] for i in range(0, 1051, 25)]
    ride = Course(points, vehicle=True)
    assert ride.length == 1050
    for kw in ({}, {"vehicle": "on"}, {"vehicle": 1}):
        with pytest.raises(Uncertain):
            Course(points, **kw)
    with pytest.raises(Uncertain):
        Course(points + [[1051, 0]], vehicle=True)
    with pytest.raises(Uncertain):
        Course([[0, 0], [46, 0]], vehicle=True)


def test_a_corner_is_not_a_straight_line():
    course = Course([[0, 0], [20, 0], [20, 15]])
    assert np.allclose(course.at(-1), [0, 0])
    assert np.allclose(course.look(0), [12, 0])
    assert np.allclose(course.look(15), [20, 0], atol=0.51)
    assert np.allclose(course.look(21), [20, 13])
    assert np.allclose(course.at(500), [20, 15])


def test_stride_sign_and_bounds():
    assert stride(10, 8)[0] < 0 < stride(10, -8)[0]
    assert 400 <= stride(15, 0)[2] <= 3260
    with pytest.raises(Uncertain):
        stride(8, 42)


class Playback:
    engine = None

    def __init__(self, track, start=(0, 0), last=(9, 0)):
        self.fixes = [dict(yaw=0.0, score=0.96, margin=0.2)]
        self.ends = iter([start, last])
        self.frames = iter(track)
        self.atlas = self
        self.actions = []

    def fix(self):
        return next(self.ends), 0, None

    def hud(self):
        return next(self.frames)

    def global_fix(self, image, engine=None):
        return SimpleNamespace(xy=image, yaw=0, score=0.94, margin=0.12)

    def swipe(self, *args):
        self.actions.append(args)


@pytest.mark.parametrize(
    "obs,finish,label",
    [
        ((9, 0.1), (9, 0), "arrived"),
        ((9, 0), (11, 0), "end_mismatch"),
        ((0, 0), (0, 0), "no_progress"),
        ((100, 5), (100, 5), "impossible_step"),
        ((6, 6), (6, 6), "outside_corridor"),
    ],
)
def test_final_requires_recheck(obs, finish, label):
    device = Playback([obs], last=finish)
    r = run_course(device, [[0, 0], [9, 0]], pause=lambda t: None)
    assert r["status"] == label
    assert len(device.actions) == 1


def test_no_move_on_wrong_start():
    device = Playback([], start=(20, 0))
    assert run_course(device, [[0, 0], [9, 0]])["status"] == "start_mismatch"
    assert device.actions == []
