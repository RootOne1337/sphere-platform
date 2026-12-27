from types import SimpleNamespace

import pytest

from scripts.pilot.black_russia_placement import Placement
from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_yard_start import Slot, Yard

a = Slot(10, (0.0, 0.0), 30.0, 32.0)
b = Slot(11, (0.0, 4.0), 30.0, 32.0)
yard = Yard((a, b), (10, 11))


def pose(x=0.0, y=0.0, yaw=32.0):
    return SimpleNamespace(xy=(x, y), arrow=-60.0, yaw=yaw, luma=0.725, detail=0.89, broad=False)


def step(g, t, v=0, **kw):
    opts = dict(speed=v, pose=pose() if v == 0 else None, pedals=True, empty=False, throttle=False)
    return g.observe(t, **(opts | kw))


def test_small_positive_read_after_payment_then_still_and_single_use():
    g = Placement(yard, (10, 11), 0.0)
    assert step(g, 1.141, 4) is None
    assert step(g, 1.625) is None
    assert step(g, 2.139, pose=pose(0.034))[0] == 10
    with pytest.raises(Uncertain, match="closed"):
        step(g, 2.5)


@pytest.mark.parametrize("partial", [(), (11,), (10, 12), (10, 11, 12)])
def test_require_prepared_slots(partial):
    with pytest.raises(Uncertain, match="unprepared"):
        Placement(yard, partial, 0.0)


@pytest.mark.parametrize(
    "at,opts",
    [
        (1.4, dict(speed=None)),
        (1.4, dict(speed=4)),
        (1.4, dict(pose=None)),
        (1.4, dict(pedals=False)),
        (2.6, dict(pose=None)),
    ],
)
def test_any_intervening_unknown_resets_pair(at, opts):
    g = Placement(yard, (10, 11), 0.0)
    assert step(g, 1.0) is None
    assert step(g, at, **opts) is None
    assert step(g, at + 0.4) is None
    assert step(g, at + 0.9)[0] == 10


@pytest.mark.parametrize(
    "at,opts",
    [
        (1.0, {}),
        (0.75, {}),
        (11.31, {}),
        (float("nan"), {}),
        (1.4, dict(throttle=True)),
        (1.4, dict(empty=True)),
        (1.4, dict(speed=10)),
        (5.0, dict(speed=1)),
        (2.0, dict(speed=float("nan"))),
        (2.0, dict(speed=-1)),
        (1.4, dict(pose=pose(0.3))),
        (1.4, dict(pose=pose(y=4.0))),
        (1.4, dict(pose=pose(yaw=34.0))),
    ],
)
def test_abort_is_terminal(at, opts):
    g = Placement(yard, (10, 11), 0.0)
    assert step(g, 1.0) is None
    with pytest.raises(Uncertain):
        step(g, at, **opts)
    with pytest.raises(Uncertain, match="closed"):
        step(g, 2.8)


def test_too_close_and_too_far_views_do_not_confirm():
    g = Placement(yard, (10, 11), 0.0)
    assert step(g, 1.0) is None
    assert step(g, 1.04) is None
    assert step(g, 3.0) is None
    assert step(g, 3.2)[0] == 10
