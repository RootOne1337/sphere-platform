from dataclasses import replace

import pytest

from scripts.pilot.black_russia_parked_pan import plan_pan, verify_pan
from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_rejoin import AtRest


def fix(t, **kw):
    return replace(AtRest(t, (1.0, 2.0), 114.18, 64.28, 0.86, 0.91, 0, True), **kw)


def plan(a=None, b=None, **kw):
    inputs = dict(
        last=dict(x=1.30, y=1.70, dir=110.77, yaw=60.87, v=5, meter="ocr", source="fit"),
        history=[[i, 0, False, True] for i in range(3)],
        trial_state="released",
        gas_state="off",
    )
    return plan_pan(a or fix(0), b or fix(420), **(inputs | kw))


def test_turn_inside_measured_stop():
    cmd = plan()
    assert cmd.dx == -171
    verify_pan(cmd, fix(1240, yaw=113.0), fix(1700, yaw=112.0))
    assert (
        plan(
            fix(0, heading=70),
            fix(420, heading=70),
            last=dict(x=1, y=2, dir=70, yaw=64, v=0, meter="ocr", source="fit"),
        )
        is None
    )


def test_wrap_around():
    cmd = plan(
        fix(0, heading=160, yaw=-157),
        fix(400, heading=160, yaw=-157),
        last=dict(x=1, y=2, dir=160, yaw=-158, v=6, meter="ocr", source="fit"),
    )
    assert cmd.dx == 147
    verify_pan(cmd, fix(1400, heading=160, yaw=163), fix(1750, heading=160, yaw=164))


@pytest.mark.parametrize(
    "kw",
    [
        dict(gas_state="unknown"),
        dict(trial_state="aborted"),
        dict(history=[]),
        dict(history=[[0, 0, True, True]] * 3),
        dict(history=[[0, False, False, True]] * 3),
        dict(last={}),
    ],
)
def test_release_failures(kw):
    with pytest.raises(Uncertain):
        plan(**kw)


@pytest.mark.parametrize(
    "p",
    [
        fix(400, speed=1),
        fix(400, xy=(2.0, 2.0)),
        fix(400, idle=False),
        fix(400, yaw=70),
        fix(400, heading=132.0),
        fix(400, detail=0.3),
        fix(8),
        fix(1900),
    ],
)
def test_bad_before(p):
    with pytest.raises(Uncertain):
        plan(b=p)


@pytest.mark.parametrize(
    "kw",
    [
        dict(yaw=64.0),
        dict(yaw=92.0),
        dict(speed=3),
        dict(heading=119),
        dict(xy=(1.44, 2.0)),
        dict(detail=0.4),
        dict(score=0.61),
    ],
)
def test_must_recheck_after_pan(kw):
    params = dict(yaw=114.0) | kw
    with pytest.raises(Uncertain):
        verify_pan(plan(), fix(1110, **params), fix(1610, **params))


def test_never_reuse_old_frames():
    with pytest.raises(Uncertain):
        verify_pan(plan(), fix(70, yaw=114.0), fix(390, yaw=114.0))


@pytest.mark.parametrize("side", [-1, 1])
def test_surveyed_turn_preview_keeps_original_post_pan_checks(side):
    from scripts.pilot.black_russia_course import Course

    lane = Course(
        [(0.0, 0.0), (2.0, 0.65 * side), (8.0, 4.7 * side), (24.0, 15.0 * side)], vehicle=True
    )
    a = fix(0, xy=(0.0, 0.0), heading=0.0, yaw=-28.0 * side)
    b = replace(a, ms=424)
    last = dict(
        x=0.0, y=0.0, dir=0.0, yaw=-28.0 * side, v=1, meter="ocr", source="fit", s=0.0, road="stop"
    )
    cmd = plan(a, b, last=last, course=lane)
    assert cmd.dx == -120 * side
    assert plan(a, b, last=last).dx == -96 * side
    assert plan(a, b, last=dict(last, road="watch"), course=lane).dx == -96 * side
    assert plan(a, b, last=dict(last, v=8), course=lane).dx == -96 * side
    c = replace(b, ms=1021, yaw=7.0 * side)
    verify_pan(cmd, c, replace(c, ms=1388))
    with pytest.raises(Uncertain, match="pan_failed"):
        verify_pan(
            cmd, replace(c, yaw=10.0 * side), replace(c, ms=1388, yaw=10.6 * side, heading=0.0)
        )
    with pytest.raises(Uncertain, match="pan_station"):
        plan(a, b, last=dict(last, s=float("nan")), course=lane)
