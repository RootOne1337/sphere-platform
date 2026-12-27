import math
from dataclasses import replace

import pytest

from scripts.pilot.black_russia_camera_rest import camera_turn, verify_turn
from scripts.pilot.black_russia_radar import Uncertain, wrap
from scripts.pilot.black_russia_rejoin import AtRest

ONE = AtRest(60, (-2454.55, 85.48), -57.26, -77.54, 0.92, 0.95, 0, True)
TWO = replace(ONE, ms=281, xy=(-2454.56, 85.47), heading=-57.25, yaw=-77.53)
A = replace(TWO, ms=1364, xy=(-2454.55, 85.42), heading=-59.59, yaw=-54.93)
B = replace(A, ms=1790, xy=(-2454.54, 85.38), heading=-59.4, yaw=-54.74)


def plan(first=ONE, second=TWO, **kw):
    opts = dict(released=True, healthy=True, attempted=False, now_ms=second.ms + 18)
    return camera_turn(first, second, **(opts | kw))


def confirm(first=A, second=B, **kw):
    return verify_turn(plan(), first, second, **(dict(now_ms=second.ms + 22, healthy=True) | kw))


def test_turn_at_crossing_need_new_route():
    assert plan().pixels == -69
    assert confirm() is B
    assert plan(A, B) is None


@pytest.mark.parametrize(
    "heading,yaw,sign", [(179, -159, 1), (-175, 171, -1), (136, 175, 1), (90, 50, -1)]
)
def test_turn_direction(heading, yaw, sign):
    first = replace(ONE, heading=heading, yaw=yaw)
    proposal = plan(first, replace(first, ms=TWO.ms))
    assert 37 <= sign * proposal.pixels <= 137
    aligned = replace(first, ms=A.ms, yaw=wrap(heading))
    second = replace(aligned, ms=B.ms)
    assert verify_turn(proposal, aligned, second, now_ms=B.ms, healthy=True) == second


@pytest.mark.parametrize(
    "guard",
    [
        {"released": False},
        {"healthy": False},
        {"attempted": True},
        {"released": 1},
        {"attempted": 0},
        {"now_ms": 0},
        {"now_ms": 680},
    ],
)
def test_one_fresh_attempt(guard):
    with pytest.raises(Uncertain):
        plan(**guard)


@pytest.mark.parametrize(
    "change",
    [
        {"ms": 47},
        {"ms": 70},
        {"ms": 1900},
        {"speed": False},
        {"speed": 1},
        {"speed": None},
        {"idle": 0},
        {"idle": False},
        {"heading": -22},
        {"heading": -53},
        {"yaw": -80},
        {"score": 0.66},
        {"detail": 0.61},
        {"yaw": math.inf},
        {"score": math.nan},
        {"xy": None},
        {"xy": (1.0,)},
        {"xy": (-2454.0, 86.0)},
    ],
)
def test_reject_uncertain(change):
    with pytest.raises(Uncertain):
        plan(ONE, replace(TWO, **change))


@pytest.mark.parametrize("d1,d2", [(41, 41), (-43, -43), (10.9, 11.3), (14, 18.1)])
def test_not_close_or_already_close(d1, d2):
    with pytest.raises(Uncertain):
        plan(replace(ONE, heading=ONE.yaw + d1), replace(TWO, heading=TWO.yaw + d2))


@pytest.mark.parametrize(
    "changes",
    [
        dict(speed=1),
        dict(speed=None),
        dict(yaw=-75),
        dict(heading=-51),
        dict(xy=(-2453.88, 85.48)),
        dict(heading=-70, yaw=-71),
    ],
)
def test_reject_skid_or_incomplete_pan(changes):
    with pytest.raises(Uncertain):
        confirm(replace(A, **changes), replace(B, **changes))


def test_new_session_not_valid():
    with pytest.raises(Uncertain):
        confirm(healthy=False)
    with pytest.raises(Uncertain):
        confirm(now_ms=B.ms + 420)
    with pytest.raises(Uncertain):
        confirm(replace(A, ms=290), replace(B, ms=460))
    with pytest.raises(Uncertain):
        confirm(replace(A, ms=3600), replace(B, ms=3965))
    with pytest.raises(Uncertain):
        verify_turn(replace(plan(), pixels=69), A, B, now_ms=B.ms, healthy=True)
