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


def test_wait_times_out_on_a_parked_car():
    from scripts.pilot.black_russia_clearance import TrafficPause

    wait = TrafficPause()
    kwargs = dict(boxes=[truck], speed=0, xy=(0.0, 0.0), heading=7.0, skew=0.0)
    assert all(wait.observe(ms=t, **kwargs) == "wait" for t in range(0, 3900, 150))
    assert wait.observe(ms=3900, **kwargs) == "stop"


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
