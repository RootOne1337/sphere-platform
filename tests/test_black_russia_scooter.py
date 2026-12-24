from types import SimpleNamespace

import pytest

from scripts.pilot import black_russia_scooter as sc
from scripts.pilot.black_russia_course import Projection
from scripts.pilot.black_russia_field import Pose
from scripts.pilot.black_russia_radar import Uncertain


def pose(x):
    return Pose((x, 0), 0, 0.91, 0.93, -90)


def sample(driver, ms, x=0, v=0, mode="fit"):
    cmd = driver.decide(ms, pose(x), None, mode, Projection(x, 0), v)
    return cmd[0] if isinstance(cmd, tuple) else cmd


def driver(execute=False):
    a = sc.Scooter(None, [[0, 0], [40, 0]], pose(0), execute=execute)
    assert sample(a, 1000) == sample(a, 1125) == sc.PROBE
    return a


def test_observation_is_default_and_latches():
    a = driver()
    assert sample(a, 1250) == sc.STOP
    assert a.status == "observed"
    assert sample(a, 1375) == sc.STOP and len(a.rows) == 3
    assert all(r["power"] == 0 for r in a.rows)


def test_live_requires_stationary_pair_and_respects_feedback_loss():
    a = driver(True)
    assert sample(a, 1250) == 1000
    assert sample(a, 1375, 1, 7, "gps") == 0
    assert sample(a, 1500, 2, None) == 0
    assert sample(a, 1900, 2, 7) == sc.STOP and a.status == "stale_measurement"
    with pytest.raises(Uncertain):
        sc.Scooter(None, [[0, 0], [20, 0]], pose(8))
    b = sc.Scooter(None, [[0, 0], [20, 0]], pose(0), execute=True)
    assert sample(b, 1, v=5) == sc.STOP


def test_do_not_turn_around_to_hit_a_close_endpoint():
    a = driver(True)
    assert sample(a, 1240, 39.8, 0) == sc.STOP and a.status == "stopped"
    b = driver(True)
    assert sample(b, 1250, 10, 42) == sc.STOP and b.status == "overspeed"


def test_disconnect_keeps_trace_and_never_qualifies_as_parked(monkeypatch):
    s = SimpleNamespace(
        game=SimpleNamespace(adb=["adb", "-s", "dev"], guard=lambda: True),
        atlas=SimpleNamespace(raster=None),
    )

    def drop(adb, serial, guard, driver, **kwargs):
        sample(driver, 0)
        raise sc.TrialError("closed (timeout)")

    monkeypatch.setattr(sc, "first_pose", lambda session: pose(0))
    monkeypatch.setattr(sc, "sample", drop)
    r = sc.trial(s, "adb", "dev", [[0, 0], [10, 0]], execute=True)
    assert r["status"] == "interrupted" and len(r["trace"]) == 1 and "timeout" in r["reason"]
    with pytest.raises(Uncertain):
        sc.trial(s, "adb", "wrong", [[0, 0], [10, 0]])


def test_repeated_observation_loss_and_bad_order_end_run():
    a = driver(True)
    for i in range(5):
        sample(a, 1250 + i * 120, 1, None)
    assert a.status == "speed_missing"
    b = driver(True)
    assert b(0, 1230, None, None, None) == sc.STOP and b.status == "sequence"
