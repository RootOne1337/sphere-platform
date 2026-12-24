import pytest

from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_ride import Envelope, Pace, pedal, steer, target


def test_double_brake_regression_from_urban_capture():
    rows = []
    for ms, speed in [(0, 31), (145, 30), (279, 18), (424, 5)]:
        cmd = pedal(ms, speed, 20, 400, rows)
        rows.append(dict(ms=ms, power=cmd))
    assert [r["power"] for r in rows] == [-1, 0, 0, 0]
    assert pedal(567, 4, 20, 400, rows) == 1
    assert pedal(567, 30, 20, 400, rows) == -1


@pytest.mark.parametrize("period", [72, 113, 125, 155, 250, 260])
def test_one_pulse_per_observation_window(period):
    rows = []
    for ms in range(0, 3200, period):
        rows.append(dict(ms=ms, power=pedal(ms, 32, 14, 50, rows)))
    taps = [p["ms"] for p in rows if p["power"] < 0]
    assert len(taps) > 4 and min(b - a for a, b in zip(taps, taps[1:])) >= 485


def test_coasts_before_turn_and_does_not_accelerate_near_the_end():
    route = Course([[0, 0], [40, 0], [80, 0], [80, 40], [80, 80]], vehicle=True)
    env = Envelope(route)
    assert env.pace(37, 25).speed > 30
    assert env.pace(65, 30).speed < 31
    assert env.pace(75, 26).tight
    assert env.pace(80, 19).speed <= 14
    assert env.pace(158, 12).speed < 13
    assert env.pace(160, 0).look < 6
    with pytest.raises(Uncertain):
        Envelope(route, 46)
    with pytest.raises(Uncertain):
        env.pace(-1, 20)


def test_power_and_steering_limits():
    assert not pedal(0, None, 20, 200, [])
    assert not pedal(0, 5, 20, 1, [])
    assert not pedal(0, 4, 20, 32, [], trusted=False)
    assert pedal(0, 13, 15, 1, []) == -1
    assert pedal(0, 3, 17, 20, []) == 1
    assert pedal(1000, 3, 17, 20, [dict(ms=150, power=1)]) == 0
    assert not pedal(490, 15, 33, 300, [dict(ms=120 * i, power=1) for i in range(4)])
    assert steer(5, 179, [dict(dir=176)] * 2, 16) == 0
    assert steer(-55, 0, [], 30) == 53
    assert steer(55, 0, [], 30, tight=True) == -61
    assert steer(54, 0, [], 3) == 0
    assert steer(18, -179, [dict(dir=179)] * 2, 30) == -25
    assert target(Pace(32, 8, False), 5, 0, 120) == 32
    assert target(Pace(32, 8, False), -40, 0, 60) < 17
