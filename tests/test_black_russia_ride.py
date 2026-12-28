import pytest

from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_ride import Envelope, Pace, pedal, steer, target


def straight(n=320):
    return Course([(x, 0) for x in range(0, n + 1, 20)], vehicle=True)


def test_reviewed_straight_releases_early_and_brakes():
    env = Envelope(straight(), 36, highway=((50, 195),))
    assert env.pace(25, 34).speed <= 36
    assert target(env.pace(102, 40), 1, 0.2, 102) == 43
    assert target(env.pace(102, 41), 7, 0.2, 102) < 36
    assert target(env.pace(102, 37), 0.2, 1.3, 102) < 36
    assert env.pace(181, 41).speed <= 36
    assert env.pace(275, 34).speed <= 36
    assert not env.motorway(196) and env.motorway(75)
    assert pedal(0, 39, 43, 120, [], highway=True) == 1
    assert pedal(0, 41, 43, 120, [], highway=True) == 0
    assert pedal(0, 45, 43, 120, [], highway=True) == -1
    assert pedal(0, 39, 43, 120, []) == 0
    assert pedal(0, 40, 43, 120, [], trusted=False, highway=True) == 0


@pytest.mark.parametrize(
    "bounds",
    [((-1, 241),), ((0, 350),), ((20, 90),), ((20, 210), (209, 310)), ((float("nan"), 200),)],
)
def test_bad_speed_window(bounds):
    with pytest.raises(Uncertain):
        Envelope(straight(), 36, highway=bounds)


def test_highway_mark_does_not_override_an_actual_turn():
    course = Course(
        [(x, 0) for x in range(0, 121, 20)] + [(120, y) for y in range(20, 201, 20)], vehicle=True
    )
    env = Envelope(course, 36, highway=((0, 310),))
    assert env.pace(66, 38).speed == 43
    assert env.pace(101, 38).speed <= 36
    assert env.pace(120, 30).speed < 16
    assert env.pace(302, 22).speed <= 24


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


def test_extra_low_speed_pulses_only_with_motion_on_clear_track():
    rows = [
        dict(
            ms=i * 123,
            s=i * 0.13,
            power=1,
            turn=8.0,
            off=0.25,
            v=6,
            meter="ocr",
            source="fit",
            road="watch",
        )
        for i in range(6)
    ]
    assert [pedal(123 * n, 6, 25, 30, rows[:n]) for n in (4, 5, 6)] == [1, 1, 0]
    assert not pedal(636, 6, 25, 30, rows[:5])
    for change in (
        dict(road="wait"),
        dict(meter="contrast"),
        dict(source="coast"),
        dict(off=2.0),
        dict(turn=28.0),
        dict(v=25),
        dict(ms=32),
    ):
        bad = rows[:4]
        bad[1] = {**bad[1], **change}
        assert not pedal(492, 6, 25, 30, bad)
    assert not pedal(492, 6, 25, 30, [dict(r, s=0.01) for r in rows[:4]])
    for kmh, goal, left in [(21, 31, 50), (15, 19, 30), (6, 25, 11)]:
        assert not pedal(492, kmh, goal, left, rows[:4])
    assert not pedal(492, 6, 25, 30, rows[:4], trusted=False)
    assert pedal(492, 19, 8, 30, rows[:4]) == -1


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


def test_surveyed_finish_horizon_blends_without_increasing_cap_or_path():
    path = straight(60)
    standard = Envelope(path, 29)
    tuned = Envelope(path, 29, smooth_finish=True)
    assert tuned.smooth_finish
    assert tuned.pace(38.0, 11.0) == standard.pace(38.0, 11.0)
    assert tuned.pace(40.5, 11.0).look == pytest.approx((6.0 + 11.0) * 0.5)
    assert tuned.pace(43.0, 11.0).look == pytest.approx(11.0)
    assert tuned.pace(48.0, 23.0) == standard.pace(48.0, 23.0)
    for s in range(61):
        for v in (0, 10, 20, 22, 23, 46):
            a, b = standard.pace(s, v), tuned.pace(s, v)
            assert a.speed == b.speed and a.tight == b.tight
    assert tuple(path.at(57.0 + tuned.pace(57.0, 4.0).look)) == (60.0, 0.0)
    assert pedal(150, 0, 9.0, 2.35, []) == 0


@pytest.mark.parametrize(
    "route",
    [
        [(0.0, 0.0), (19.0, 0.0), (32.0, 0.0)],
        [(0.0, 0.0), (34.0, 0.0), (34.0, 16.0)],
        [(0.0, 0.0), (35.0, 0.0), (35.3, 0.14), (35.6, 0.0), (50.0, 0.0)],
    ],
)
def test_finish_does_not_skip_unsurveyed_or_tight_corner(route):
    path = Course(route, vehicle=True)
    old = Envelope(path)
    guarded = Envelope(path, smooth_finish=True)
    assert not guarded.smooth_finish
    for s in range(int(path.length) + 1):
        assert old.pace(s, 10.0) == guarded.pace(s, 10.0)


def test_finish_can_cross_angle_wrap_and_ignore_earlier_turn():
    path = Course(
        [(38.0, -27.0), (38.0, 0.0), (25.0, 0.6), (10.0, 0.0), (0.0, -0.25)], vehicle=True
    )
    assert Envelope(path, smooth_finish=True).smooth_finish
    assert not Envelope(path).smooth_finish
    with pytest.raises(Uncertain, match="invalid_finish_mode"):
        Envelope(path, smooth_finish=1)


def coast_rows():
    return [
        dict(
            ms=t,
            s=s,
            v=speed,
            source="fit",
            meter="ocr",
            power=0,
            road="watch",
            objects=[],
            turn=-15.0,
            off=0.61,
            score=0.9,
            fine=0.92,
        )
        for t, s, speed in [(110, 20, 10), (250, 20.44, 8), (382, 20.76, 6), (512, 21.0, 5)]
    ]


def test_surveyed_tail_single_rolling_command():
    rows = coast_rows()
    assert pedal(640, 4, 8.0, 2.55, rows) == 0
    assert pedal(640, 4, 8.0, 2.55, rows, gentle_finish=True) == 1
    assert pedal(640, 4, 8.0, 2.55, rows, gentle_finish=1) == 0
    assert pedal(640, 4, 8.0, 2.55, rows, gentle_finish=True, trusted=False) == 0
    assert pedal(640, 4, 8.0, 2.55, rows, gentle_finish=True, highway=True) == 0
    for d in (0.0, 2.40, 2.45, 2.70, 2.98, 3.3):
        assert pedal(640, 4, 8.0, d, rows, gentle_finish=True) == 0
    for v in (None, 5, 7, 9):
        assert pedal(640, v, 8.0, 2.55, rows, gentle_finish=True) == 0
    assert pedal(640, 4, 8.0, 2.55, rows[-3:], gentle_finish=True) == 0
    assert pedal(749, 4, 8.0, 2.55, rows, gentle_finish=True) == 0


@pytest.mark.parametrize(
    "bad",
    [
        dict(v=6),
        dict(v=None),
        dict(power=1),
        dict(power=-1),
        dict(meter="radar"),
        dict(source="gps"),
        dict(road="coast"),
        dict(objects=["car"]),
        dict(broad=True),
        dict(glyphs=["car"]),
        dict(detection_gap=True),
        dict(off=1.2),
        dict(turn=25.0),
        dict(score=0.6),
        dict(fine=0.6),
        dict(s=19.0),
        dict(ms=390),
    ],
)
def test_terminal_tick_requires_complete_history(bad):
    rows = coast_rows()
    rows[-1].update(bad)
    assert pedal(640, 4, 8.0, 2.55, rows, gentle_finish=True) == 0


@pytest.mark.parametrize("key", ["turn", "off", "fine", "score", "s", "v"])
@pytest.mark.parametrize("value", [None, "0.91", True, float("inf"), float("nan")])
def test_finish_tick_refuses_bad_telemetry(key, value):
    rows = coast_rows()
    del rows[-1][key]
    assert pedal(640, 4, 8.0, 2.55, rows, gentle_finish=True) == 0
    rows[-1][key] = value
    assert pedal(640, 4, 8.0, 2.55, rows, gentle_finish=True) == 0
