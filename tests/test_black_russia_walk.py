"""Static signals, recorded gesture invariants and fail-closed motion. No device I/O."""

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_radar as r
from scripts.pilot import black_russia_walk as w


def texture():
    plate = np.full((234, 234, 3), (91, 74, 76), np.uint8)
    for x, y, a, b in [
        (39, 64, 78, 43),
        (120, 35, 54, 30),
        (137, 120, 31, 86),
        (46, 122, 32, 28),
        (91, 167, 40, 28),
    ]:
        cv2.rectangle(plate, (x, y), (x + a, y + b), (170, 151, 154), -1)
    cv2.line(plate, (4, 39), (207, 137), (141, 110, 110), 8)
    return plate


def image():
    result = np.zeros((1080, 1920, 3), np.uint8)
    result[43:277, 43:277] = texture()
    points = np.array([[159, 144], [148, 169], [159, 164], [170, 169]], np.int32)
    cv2.fillPoly(result, [points], (44, 193, 248))
    return result


def affine(a, deg, x, y):
    matrix = cv2.getRotationMatrix2D(r.CENTER, deg, 1)
    matrix[:, 2] += (x, -y)
    return cv2.warpAffine(a, matrix, (234, 234))


@pytest.mark.parametrize("angle,x,y", [(0, 2, -5), (9.4, -3, 1), (-23.6, 0, -6), (128, 0, 0)])
def test_rotation_and_translation(angle, x, y):
    a = texture()
    b = affine(a, angle, x, y)
    shift = r.register(a, b, angle + 3, 18)
    assert abs(r.wrap(shift.angle - angle)) < 0.8
    assert np.allclose(shift.translation, [x, y], atol=0.65)
    assert shift.separation > 0.03


def test_camera_frame_has_world_sign_and_scale():
    shift = r.Shift(-4, (0, -5.4), 0.8, 0.2)
    assert np.allclose(shift.apply((2, -4), 86, pixels_per_meter=1.08)[0], [2, 1])
    assert np.allclose(shift.apply((2, -4), -4, pixels_per_meter=1.08)[0], [7, -4])
    for scale in [0, float("inf"), 4]:
        with pytest.raises(r.Uncertain):
            shift.apply([0, 0], 90, pixels_per_meter=scale)
    assert abs(r.mini_angle(r.tile(image())) - 90) < 3.0


def test_degenerate_screens_and_inconsistent_displacement():
    for frame in (np.zeros((1280, 720, 3), np.uint8), np.zeros((1920, 1080))):
        with pytest.raises(r.Uncertain):
            r.tile(frame)
    a = texture()
    with pytest.raises(r.Uncertain):
        r.register(a, a * 0)
    with pytest.raises(r.Uncertain):
        r.mini_angle(a)
    with pytest.raises(r.Uncertain):
        w.tracked_motion(a, a, (1, 1), 84, 900)
    with pytest.raises(r.Uncertain):
        w.tracked_motion(a, affine(a, 0, 0, -10), (1, 1), 84, 550)


def test_durations_bounded_and_relative_turn():
    assert w.aim((0, 0), (0, 1), 90) == 0 and w.aim((0, 0), (0, 1), -179) == -91
    assert w.stick(5.0, 0) == (0, -184, 1210) and w.stick(8.9, 10)[0] < 0
    assert w.stick(8.9, 10)[2] == 1710
    for args in ((24, 0), (1.2, 0), (5, 30), (5, float("nan"))):
        with pytest.raises(r.Uncertain):
            w.stick(*args)


BOX = w.Bounds(-10, 10, -10, 10)


@pytest.mark.parametrize(
    "plan", [[], [[99, 4]], [[0, 0], [0, 0]], [[1, 1], [-9, -9]], [[0, 0]] * 7, [[float("nan"), 0]]]
)
def test_reject_plan_before_observation(plan):
    with pytest.raises(r.Uncertain):
        w.feedback(None, plan, BOX)


def test_reached_requires_independent_end_fix():
    class OneLeg:
        def __init__(self, last):
            self.last = last
            self.img = image()
            self.calls = 0

        def fix(self):
            self.calls += 1
            return ((0, 0) if self.calls == 1 else self.last), 90, self.img

        def step(self, dx, dy, ms):
            assert (dx, dy) == (0, -184)
            b = image()
            r.tile(b)[:] = affine(r.tile(self.img), 0, 0, -5)
            return b

    for last, result in [((0, 4.9), "verified_end"), ((0, -2), "end_mismatch")]:
        sensor = OneLeg(last)
        response = w.feedback(sensor, [[0, 4.9]], BOX)
        assert response["outcome"] == result
        assert sensor.calls == 2 and response["inputs"] == 1


def test_lost_tracking_stops_with_no_retry():
    class Frozen:
        def fix(self):
            return (0, 0), 90, image()

        def step(self, *args):
            return image()

    reply = w.feedback(Frozen(), [[0, 5]], BOX)
    assert reply["outcome"] == "no_motion" and reply["inputs"] == 1
