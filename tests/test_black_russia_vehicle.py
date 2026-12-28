import numpy as np
import pytest

from scripts.pilot import black_russia_vehicle as v
from scripts.pilot.black_russia_field import Pose
from scripts.pilot.black_russia_radar import Uncertain

p = Pose((105, 30), 90, 0.88, 0.86, 0.0)
guide = v.Guide((100, 5), (100, 70))


@pytest.mark.parametrize(
    "heading,start,end,xy",
    [
        (90, (100, 5), (100, 70), (105, 30)),
        (180, (40, 20), (-20, 20), (11, 25)),
        (-90, (0, 30), (0, -10), (-5, 20)),
        (0, (-30, 5), (10, 5), (-15, 0)),
    ],
)
def test_signed_guide_projection(heading, start, end, xy):
    q = Pose(xy, heading, 0.86, 0.86, heading - 90)
    got = v.Guide(start, end).project(q, np.array(xy), (0.2, -5))
    assert np.allclose(got[0], xy)


def test_unknown_direction_position_and_ambiguous_line(monkeypatch):
    assert guide.project(p, np.array([105, 80]), (0, -5)) is None
    assert guide.project(p, np.array([100, 20]), (0, -5)) is None
    assert guide.project(p, np.array([105, 30]), (10, -5)) is None
    a = v.Tracker(None, p, [guide, guide])
    a.last_good = 1100
    assert a.bridge(None, (0, -5), 1211, 0.111, 21, 21) is None


def test_time_limited_bridge_never_refreshes_its_own_timestamp(monkeypatch):
    a = v.Tracker(None, p, [guide])
    monkeypatch.setattr(v, "mini_angle", lambda roi: 90)
    monkeypatch.setattr(v, "line", lambda roi: (0, -5))

    def weak(*args):
        raise Uncertain("weak_registration")

    monkeypatch.setattr(v, "relocate", weak)
    with pytest.raises(Uncertain):
        a.observe(None, 1130, 20, None)
    a.last_good = 1100
    q, gps, source = a.observe(None, 1230, 20, dict(ms=1100, v=20))
    assert source == "gps" and a.last_good == 1100 and q.xy[1] > 30.6
    with pytest.raises(Uncertain):
        a.observe(None, 2150, 20, dict(ms=2050, v=20))
    with pytest.raises(Uncertain):
        a.observe(None, 1420, None, dict(ms=1310, v=20))


def test_jump_cannot_reset_estimate(monkeypatch):
    a = v.Tracker(None, p)
    monkeypatch.setattr(v, "relocate", lambda *a: Pose((100, 100), 90, 0.99, 0.99, 0))
    with pytest.raises(Uncertain, match="jump"):
        a.observe(None, 1111, 17, dict(ms=1000, v=16))
    assert a.pose == p and a.last_good is None
    with pytest.raises(Uncertain, match="stale"):
        a.observe(None, 1599, 10, dict(ms=1000, v=10))


def test_checked_local_update_cannot_renew_its_own_primary_evidence(monkeypatch):
    a = v.Tracker(None, p)
    a.last_good = 1000
    q = Pose((105, 30.9), 90, 0.77, 0.58, 0.0)
    monkeypatch.setattr(v, "recover_alignment", lambda *args, **kw: q)
    result = a.verify_single(None, 1130, 25, dict(ms=1000, source="fit"), "low_align")
    assert result == (q, None, "alignment")
    assert a.pose == q and a.last_good == 1000
    for previous in (
        None,
        dict(ms=1130, source="fit"),
        dict(ms=1000, source="gps"),
        dict(ms=1130, source="alignment"),
    ):
        with pytest.raises(Uncertain, match="alignment_history"):
            a.verify_single(None, 1210, 25, previous, "low_align")
    assert a.last_good == 1000
    monkeypatch.setattr(v, "relocate", lambda *args: p)
    assert a.observe(None, 1250, 24, dict(ms=1130, v=25))[2] == "fit"
    assert a.last_good == 1250


def test_local_update_retains_jump_veto_and_clock(monkeypatch):
    a = v.Tracker(None, p)
    a.last_good = 350
    bad = Pose((105, 40), 90, 0.99, 0.99, 0.0)
    monkeypatch.setattr(v, "recover_alignment", lambda *args, **kwargs: bad)
    previous = dict(ms=350, source="fit")
    for ms, speed, why in (
        (350, 20, "alignment_history"),
        (490, None, "alignment_history"),
        (610, 20, "alignment_history"),
        (480, 20, "jump"),
    ):
        with pytest.raises(Uncertain, match=why):
            a.verify_single(None, ms, speed, previous, "low_align")
        assert a.pose == p and a.last_good == 350


def test_axis_bridge_is_opt_in_and_typed():
    with pytest.raises(Uncertain, match="invalid_axis_mode"):
        v.Tracker(None, p, axis_coast=1)
    assert not v.Tracker(None, p).axis_coast
    tr = v.Tracker(None, p, axis_coast=True)
    with pytest.raises(Uncertain, match="alignment_history"):
        tr.verify_single(None, 0, 21, None, "jump")
