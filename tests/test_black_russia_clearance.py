from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.black_russia_clearance import Clearance, ObjectBox, local_model
from scripts.pilot.black_russia_radar import Uncertain

truck = ObjectBox(7, 0.76, 992, 412, 1341, 568)
person = ObjectBox(0, 0.84, 951, 405, 1040, 714)


def test_central_hazards_and_rider_exclusion():
    assert person.risk() and truck.risk()
    assert not ObjectBox(0, 0.87, 888, 461, 1054, 761).risk()
    assert not ObjectBox(3, 0.77, 770, 534, 1157, 812).risk()
    assert not ObjectBox(0, 0.80, 892, 406, 1038, 758).risk()
    assert not ObjectBox(0, 0.55, 774, 362, 856, 530).risk()
    assert not ObjectBox(7, 0.22, 992, 412, 1341, 568).risk()
    assert not ObjectBox(9, 0.83, 963, 313, 1072, 740).risk()


def test_latched_hazard_leaves_no_room_to_resume_throttle():
    c = Clearance()
    assert not c.update(0, [], 21).coast
    first = c.update(110, [truck], 21)
    assert first.coast and not first.braking
    other = c.update(250, [ObjectBox(7, 0.58, 966, 411, 1259, 574)], 22)
    assert other.coast and other.braking
    assert c.update(350, [], 19).braking
    assert c.update(470, [], 3).stop
    assert c.update(610, [], None).stop
    with pytest.raises(Uncertain, match="road_age"):
        c.update(1010, [], 1)


def test_no_pair_for_stale_unrelated_or_disappearing_hazard():
    c = Clearance()
    c.update(200, [truck], 15)
    assert not c.update(320, [person], 16).braking
    assert not c.update(640, [person], 12).braking
    assert not c.update(720, [], 14).coast
    assert c.update(865, [truck], 4).coast
    assert c.update(975, [truck], 0).stop


def test_large_camera_offset_is_not_a_forward_obstacle_but_side_contact_is():
    passing = ObjectBox(2, 0.88, 929, 376, 1239, 502)
    assert passing.risk() and not passing.risk(-42)
    assert ObjectBox(2, 0.74, 495, 349, 822, 550).risk(-42)
    assert not ObjectBox(2, 0.74, 495, 349, 822, 550).risk(42)
    c = Clearance()
    assert c.update(100, [ObjectBox(3, 0.54, 416, 676, 487, 910)], 8, skew=-46).coast
    assert c.update(230, [ObjectBox(2, 0.69, 416, 579, 718, 905)], 8, skew=-46).braking
    with pytest.raises(Uncertain, match="road_skew"):
        c.update(360, [], 8, skew=float("nan"))


def test_stationary_window_must_restart_after_a_second_obstacle():
    from scripts.pilot.black_russia_clearance import TrafficPause

    wait = TrafficPause()

    def see(ms, boxes=(), speed=0):
        return wait.observe(ms, boxes, speed=speed, xy=(2.0, 1.0), heading=-179, skew=2.0)

    assert see(0, [truck], 5) == "wait"
    for t in (108, 260, 422, 503):
        assert see(t) == "wait"
    assert see(610, [person]) == "wait"
    for t in (742, 926, 1100):
        assert see(t) == "wait"
    assert see(1250) == "ready"
    assert see(1350) == "stop"


@pytest.mark.parametrize(
    "change",
    [
        {"speed": None},
        {"speed": 1},
        {"heading": -20},
        {"ms": 450},
        {"xy": (1.0, 1.0)},
        {"skew": 22.0},
    ],
)
def test_pause_latches_on_drift_lost_observations_and_unexpected_motion(change):
    from scripts.pilot.black_russia_clearance import TrafficPause

    wait = TrafficPause()
    kwargs = dict(ms=0, boxes=[], speed=0, xy=(0, 0), heading=179, skew=0.0)
    assert wait.observe(**kwargs) == "wait"
    kwargs["ms"] = 151
    kwargs.update(change)
    assert wait.observe(**kwargs) == "stop"
    assert wait.observe(**dict(kwargs, ms=550)) == "stop"


def test_late_clearance_can_finish_but_never_erases_an_obstruction():
    from scripts.pilot.black_russia_clearance import TrafficPause

    def waiting():
        wait = TrafficPause()

        def see(t, boxes=(), **kwargs):
            options = dict(speed=0, xy=(2.0, 1.0), heading=7.0, skew=0.0)
            return wait.observe(t, boxes, **{**options, **kwargs})

        for ms in range(0, 3900, 150):
            assert see(ms, [truck]) == "wait"
        return see

    see = waiting()
    assert [see(3915 + j * 125) for j in range(5)] == ["wait"] * 4 + ["ready"]
    for change in (
        dict(boxes=[truck]),
        dict(speed=2),
        dict(boxes=[person]),
        dict(xy=(2.7, 1.0)),
        dict(crossing=(truck,)),
    ):
        see = waiting()
        assert see(3930) == "wait"
        assert see(4060, **change) == "stop"
        assert see(4180) == "stop"
    see = waiting()
    assert see(3900) == "wait"
    assert see(4210) == "wait"
    assert see(4520) == "wait"
    assert see(4810) == "stop"


def test_wait_times_out_on_a_parked_car():
    from scripts.pilot.black_russia_clearance import TrafficPause

    wait = TrafficPause()
    kwargs = dict(boxes=[truck], speed=0, xy=(0.0, 0.0), heading=7.0, skew=0.0)
    assert all(wait.observe(ms=t, **kwargs) == "wait" for t in range(0, 3900, 150))
    assert wait.observe(ms=3900, **kwargs) == "stop"


def test_overtaking_rider_is_neutral_only_while_both_tracks_shrink():
    old = [ObjectBox(3, 0.71, 648, 633, 842, 857), ObjectBox(0, 0.68, 668, 472, 840, 755)]
    now = [ObjectBox(0, 0.51, 802, 460, 916, 655), ObjectBox(3, 0.46, 810, 583, 908, 722)]

    def step(current, previous=old, **kwargs):
        c = Clearance()
        assert c.update(100, previous, 33, skew=4.66).coast
        return c, c.update(232, current, 35, **dict({"skew": 4.66}, **kwargs))

    c, passer = step(now)
    assert passer.coast and not passer.stop and not passer.braking
    assert not c.update(350, now[:1], 34, skew=4.67).braking
    assert not c.update(467, [], 33, skew=4.67).coast
    for hazard in [
        old,
        now + [truck],
        now[:1],
        now[1:],
        [now[0], ObjectBox(3, 0.88, 810, 583, 970, 722)],
    ]:
        assert step(hazard)[1].braking
    assert step(now, skew=13.0)[1].braking
    assert step(now, crossing=now)[1].braking
    c, _ = step(now)
    assert c.update(370, now, 31, skew=4.7).coast
    assert c.update(490, now, 31, skew=4.7).braking


def test_far_flank_during_low_speed_corner_can_only_coast():
    a = ObjectBox(5, 0.84, 1305, 272, 1503, 500)
    b = ObjectBox(5, 0.78, 1255, 272, 1472, 501)
    c = ObjectBox(5, 0.64, 1204, 272, 1401, 501)
    d = ObjectBox(5, 0.64, 1154, 272, 1358, 500)

    def trial():
        guard = Clearance()
        assert guard.update(100, [a], 14, skew=45.83).coast
        return guard

    guard = trial()
    for t, box, v, delta in [(218, b, 13, 51.71), (352, c, 12, 53.37), (479, d, None, 53.37)]:
        check = guard.update(t, [box], v, skew=delta)
        assert not check.braking and not check.stop and check.coast
    assert guard.update(587, [ObjectBox(5, 0.7, 1104, 272, 1308, 500)], None, skew=52).stop
    assert trial().update(218, [b], 21, skew=51.71).braking
    assert trial().update(218, [b], 13, skew=51.71, crossing=[b]).braking
    for hazard in [
        ObjectBox(5, 0.88, 1255, 272, 1472, 538),
        ObjectBox(5, 0.9, 1285, 272, 1504, 499),
        a,
    ]:
        assert trial().update(218, [hazard], 13, skew=51.71).braking
    assert trial().update(284, [b], None, skew=51.71).stop


def test_passing_car_suppresses_power_but_does_not_latch():
    c = Clearance()
    assert c.update(0, [ObjectBox(2, 0.75, 416, 387, 810, 904)], 2, skew=-11).coast
    passed = c.update(148, [ObjectBox(2, 0.63, 416, 524, 602, 782)], 2, skew=-11)
    assert passed.coast and not passed.stop and not passed.braking
    assert not c.update(300, [], 0).coast
    c = Clearance()
    a, b = ObjectBox(2, 0.44, 870, 509, 914, 534), ObjectBox(2, 0.42, 852, 508, 899, 535)
    assert c.update(10, [a], 18, skew=-11).coast
    assert not c.update(120, [b], 20, skew=-9).braking
    assert not c.update(240, [], 20).coast
    assert c.update(380, [b], 21).coast
    assert c.update(490, [a], 21).braking


def test_lateral_contact_and_crossing_keep_priority_over_parallel_motion():
    a, b = ObjectBox(2, 0.75, 416, 387, 810, 904), ObjectBox(2, 0.63, 416, 524, 602, 782)
    for rows in [([a], [a]), ([b], [a]), ([a, person], [b, person])]:
        c = Clearance()
        c.update(10, rows[0], 22)
        assert c.update(130, rows[1], 23).braking


def _approaching_car(side=-1):
    """A car in the other lane grows while its inner edge clears the rider."""
    for gap, width, top, bottom in [
        (12, 68, 420, 470),
        (30, 86, 428, 490),
        (48, 116, 430, 510),
        (86, 160, 438, 550),
        (126, 270, 448, 620),
        (254, 290, 480, 880),
    ]:
        x = 960 + side * gap
        left, right = sorted((x, x + side * width))
        yield ObjectBox(2, 0.81, left, top, right, bottom)


@pytest.mark.parametrize("side", [-1, 1])
def test_oncoming_car_in_other_lane_only_coasts_until_past(side):
    c = Clearance()
    for i, b in enumerate(_approaching_car(side)):
        a = c.update(120 * i, [b], 26, skew=-5 * side, turn=2 * side)
        assert a.coast == (i > 0) and not a.braking and not a.stop
    assert c.update(720, [], 25).coast
    assert not c.update(840, [], 25).coast


@pytest.mark.parametrize(("cruise", "power"), [(33, 0), (16, -1)])
def test_passing_car_suppresses_gas_and_preserves_a_speed_brake(cruise, power):
    from scripts.pilot.black_russia_course import Projection
    from scripts.pilot.black_russia_field import Pose
    from scripts.pilot.black_russia_scooter import Scooter

    def pose(x):
        return Pose((x, 0.3), 5, 0.91, 0.93, -90)

    driver = Scooter(
        None, [(0, 0), (40, 0), (80, 0)], pose(0), execute=True, road_model=object(), cruise=cruise
    )
    for t in (0, 120):
        driver.decide(t, pose(0), None, "fit", Projection(0, 0.3), 0)
    for i in range(40):
        x = i * 0.6
        driver.decide(240 + 120 * i, pose(x), None, "fit", Projection(x, 0.3), 18)
    cars = _approaching_car()
    for i, speed in enumerate((19, 21, 25)):
        x = 24 + i * 0.7
        driver.decide(
            5040 + 120 * i, pose(x), None, "fit", Projection(x, 0.3), speed, boxes=[next(cars)]
        )
    assert driver.rows[-1]["road"] == "coast"
    assert driver.rows[-1]["power"] == power


def test_oncoming_track_never_survives_uncertainty_or_supersedes_a_latch():
    precursor, first, second, third, *_ = _approaching_car()

    def observe(*, before=(precursor,), during=(first,), now=(second,), **changes):
        guard = Clearance()
        guard.update(0, before, 24, skew=5, turn=-2)
        guard.update(120, during, 25, skew=5, turn=-2)
        args = dict(ms=240, boxes=now, speed=26, skew=5, turn=-2)
        args.update(changes)
        return guard, guard.update(**args)

    for change in (
        dict(before=()),
        dict(before=(first,)),
        dict(during=(first, person)),
        dict(now=(second, person)),
        dict(crossing=(second,)),
        dict(ms=370),
        dict(turn=0),
        dict(turn=3),
        dict(skew=1),
        dict(skew=8),
        dict(now=(ObjectBox(2, 0.43, 796, 430, 912, 510),)),
        # A wider box can move left by its centre yet still cut in.
        dict(now=(ObjectBox(2, 0.83, 798, 430, 935, 510),)),
        dict(now=(ObjectBox(2, 0.83, 798, 430, 990, 510),)),
        dict(now=(ObjectBox(2, 0.83, 796, 430, 912, 570),)),
    ):
        assert observe(**change)[1].braking
    assert observe(speed=None)[1].stop
    # This pair alone would qualify as an ordinary outward pass. Losing the
    # stronger evidence after deferring the brake must not fall back to it.
    for change in (
        dict(speed=None),
        dict(turn=4),
        dict(skew=0),
        dict(crossing=(third,)),
        dict(boxes=(third, person)),
        dict(boxes=(ObjectBox(2, 0.39, 714, 438, 874, 550),)),
    ):
        guard, passed = observe()
        assert passed.coast and not passed.braking
        args = dict(ms=360, boxes=(third,), speed=25, skew=5, turn=-2)
        args.update(change)
        alert = guard.update(**args)
        assert alert.coast and (alert.stop if args["speed"] is None else alert.braking)
    guard, _ = observe()
    assert guard.update(360, [second], 25, skew=5, turn=-2).braking
    assert guard.update(480, [], 20).braking
    assert guard.update(600, [], 0).stop


def test_wide_silhouette_requires_a_recent_solo_rider_track():
    b = ObjectBox(0, 0.8, 817, 469, 1081, 740)
    own = ObjectBox(0, 0.8, 840, 470, 1075, 763)
    assert b.risk(43) and own.own
    c = Clearance()
    for t in (0, 150):
        assert not c.update(t, [own], 15, skew=38).coast
    assert not c.update(300, [b], 13, skew=43).coast
    assert c.update(420, [b, person], 13, skew=40).coast
    assert c.update(560, [b, person], 13, skew=39).braking
    for skew in (2, 47):
        c = Clearance()
        assert c.update(120, [b], 16, skew=skew).coast
        assert c.update(240, [b], 16, skew=skew).braking


@pytest.mark.parametrize("side", [1, -1])
def test_steering_away_from_a_flank_can_coast_through_a_weak_speed_read(side):
    def car(x, y, X, Y):
        return ObjectBox(2, 0.91, x if side == 1 else 1920 - X, y, X if side == 1 else 1920 - x, Y)

    a = car(1036, 385, 1388, 558)
    b = car(1031, 395, 1423, 588)
    c = Clearance()
    assert c.update(0, [a], None, skew=side * 10.6, turn=side * 13.9).coast
    passed = c.update(182, [b], None, skew=side * 8.4, turn=side * 15)
    assert passed.coast and not passed.stop and not passed.braking
    assert not c.update(300, [], 17, skew=side * 6, turn=side * 11).coast
    for boxes, turn in (
        ([b], -15),
        ([b], 0),
        ([car(1003, 394, 1450, 609)], 15),
        ([car(1031, 420, 1450, 791)], 15),
        ([b, person], 15),
        ([b], 60),
    ):
        c = Clearance()
        c.update(0, [a], 21, skew=side * 10.6, turn=side * 13.9)
        assert c.update(180, boxes, 21, skew=side * 8.4, turn=side * turn).braking


def test_android_crop_includes_the_last_96_rows_and_rounds_like_the_device():
    from scripts.pilot.black_russia_clearance import road_view

    f = np.zeros((1080, 1920, 3), np.uint8)
    f[910, 1502:1504] = [201, 125, 1]
    f[912:] = 255
    v = road_view(f)
    assert v.shape == (320, 544, 3)
    assert v[-1, -1].tolist() == [101, 63, 1]
    assert not v[:-1].any()
    with pytest.raises(Uncertain, match="road_frame"):
        road_view(f[:-1])


def test_pair_of_four_chevrons_requires_matching_shapes_and_separate_support():
    from scripts.pilot.black_russia_clearance import STRIPED_POST, mark_posts

    f = np.full((320, 544, 3), 187, np.uint8)
    boxes = []
    for x in (179, 295):
        for y in range(32):
            for k in range(-3, 4):
                if (y - abs(k)) % 8 in (1, 2, 3, 4) and y > abs(k):
                    f[80 + y, x + k] = 44
        boxes.append(ObjectBox(0, 0.71, 416 + 2 * x - 10, 432, 416 + 2 * x + 10, 496))
    both = mark_posts(f, boxes + [person])
    assert [b.label for b in both] == [STRIPED_POST, STRIPED_POST, 0]
    assert both[2] is person and both[2].risk()
    assert mark_posts(f, boxes[:1]) == boxes[:1]
    assert mark_posts(f, [boxes[0], boxes[0]]) == [boxes[0], boxes[0]]
    # One object now has horizontal stripes, the other loses its corroboration.
    f[80:112, 292:299] = 187
    for y in range(80, 112, 8):
        f[y + 1 : y + 5, 292:299] = 44
    assert mark_posts(f, boxes) == boxes


def test_clipped_overtake_does_not_brake_but_narrowing_gap_does():
    c = Clearance()
    for i, coords in enumerate(((416, 605, 549, 904), (416, 418, 688, 904), (416, 420, 749, 815))):
        alert = c.update(i * 122, [ObjectBox(2, 0.83, *coords)], 31, skew=2.4)
        assert alert.coast and not alert.braking and not alert.stop
    assert not c.update(481, [ObjectBox(2, 0.63, 415, 424, 786, 682)], 29, skew=2.4).coast
    other = Clearance()
    other.update(0, [ObjectBox(2, 0.8, 1242, 526, 1503, 730)], 31, skew=2)
    assert other.update(114, [ObjectBox(2, 0.79, 1094, 477, 1503, 710)], 30, skew=2).braking


def test_detection_geometry_and_strict_output_format():
    a = np.zeros((320, 544, 3), np.uint8)
    net = SimpleNamespace(
        get_inputs=lambda: [SimpleNamespace(name="im")],
        run=lambda *args: [np.array([[[320, 232, 504, 340, 0.88, 7]]])],
    )
    obs = local_model(net, a)
    assert len(obs) == 1 and obs[0].label == 7 and obs[0].left == 960 and obs[0].top == 442
    with pytest.raises(Uncertain, match="road_shape"):
        local_model(net, a[:90])
    net.run = lambda *args: [np.full((1, 1, 6), np.nan)]
    with pytest.raises(Uncertain, match="model_format"):
        local_model(net, a)
