"""Synthetic tests for a bounded, foreground-only pedestrian rejoin."""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot import black_russia_foot_resume as f
from scripts.pilot.black_russia_radar import Uncertain


def interrupted():
    return dict(
        status="lost_radar",
        test=dict(trial_state="released"),
        scene=[],
        missing=[[7, 1280, "weak_registration"]],
        trace=[
            dict(
                ms=i * 180,
                seq=i,
                x=i * 0.8,
                y=0.0,
                yaw=0.0,
                score=0.89,
                fine=0.72,
                off=0.0,
                s=i * 0.8,
                cmd=-113,
            )
            for i in range(7)
        ],
    )


def fixture():
    return (
        interrupted(),
        f.Course([[0, 0], [7, 0], [20, 0], [21, 10], [34, 10]]),
        f.Pose((6.8, 0.08), 0.5, 0.87, 0.89, -89.0),
    )


def test_preserve_corner_and_goal():
    r, c, p = fixture()
    q = f.rejoin(r, c, p, replace(p, xy=(7.1, 0.09)))
    assert q.anchor.xy == (7.1, 0.09)
    assert q.forward == pytest.approx(7.1) and q.lateral == pytest.approx(0.09)
    assert q.rest == ((7.1, 0.0), (20.0, 0.0), (21.0, 10.0), (34.0, 10.0))
    assert r["status"] == "lost_radar"


@pytest.mark.parametrize(
    "bad",
    [
        dict(test={}),
        dict(test=dict(trial_state="active")),
        dict(status="approaching_upright"),
        dict(status="no_displacement"),
        dict(status="wrong_screen_kiosk_empty"),
        dict(scene=[[6, 1080, 1]]),
        dict(scene=[{}]),
        dict(missing=[]),
        dict(blocking_panel="shop"),
        dict(missing=[[8, 1260, "weak_registration"]]),
        dict(missing=[[7, 1260, "ambiguous_site"]]),
        dict(missing=[[7, 1561, "little_detail"]]),
        dict(trace=[]),
    ],
)
def test_release_status_and_scene(bad):
    r, c, p = fixture()
    r.update(bad)
    with pytest.raises(Uncertain):
        f.rejoin(r, c, p, p)


@pytest.mark.parametrize(
    "bad",
    [
        dict(score=None),
        dict(fine=float("nan")),
        dict(cmd=2050),
        dict(seq=3),
        dict(s=1.5),
        dict(off=1.4),
        dict(x=11.0),
        dict(ms=6555),
        dict(yaw=180),
        dict(seq=6.0),
        dict(ms=-1),
    ],
)
def test_bad_row(bad):
    r, c, p = fixture()
    r["trace"][-1].update(bad)
    with pytest.raises(Uncertain):
        f.rejoin(r, c, p, p)


@pytest.mark.parametrize(
    "bad",
    [
        dict(xy=(5, 2)),
        dict(xy=(4, 0)),
        dict(xy=(9.4, 0.1)),
        dict(xy=(9.1, 1.0)),
        dict(xy=(6.0, float("inf"))),
        dict(yaw=15),
        dict(luma=0.61),
        dict(detail=0.60),
        dict(broad=True),
        dict(arrow=None),
    ],
)
def test_unsafe_pair(bad):
    r, c, p = fixture()
    a = replace(p, **bad)
    with pytest.raises(Uncertain):
        f.rejoin(r, c, a, a)


@pytest.mark.parametrize("bad", [dict(xy=(7.4, 0.09)), dict(yaw=2.1), dict(arrow=-83)])
def test_moving_pair(bad):
    r, c, p = fixture()
    with pytest.raises(Uncertain, match="moving_settle"):
        f.rejoin(r, c, p, replace(p, **bad))


def test_no_shortcuts():
    r, c, p = fixture()
    with pytest.raises(Uncertain, match="new_turn"):
        f.rejoin(r, f.Course([[0, 0], [7, 0], [8, 9], [26, 12]]), p, p)
    with pytest.raises(Uncertain, match="room"):
        f.rejoin(r, f.Course([[0, 0], [9, 0]]), p, p)
    loop = f.Course([[0, 0], [18, 0], [18, 6], [6.8, 0.01], [35, 0.01]])
    q = f.rejoin(r, loop, p, p)
    assert q.forward < 7 and (18.0, 6.0) in q.rest


def test_double_gap_and_repeat_limits():
    r, c, p = fixture()
    r["missing"].append([8, 1450, "little_detail"])
    assert f.rejoin(r, c, p, p).forward == pytest.approx(6.8)
    r["missing"].append([9, 1510, "little_detail"])
    with pytest.raises(Uncertain, match="gap"):
        f.rejoin(r, c, p, p)


def test_confirm_reads_two_fresh_native_frames(monkeypatch):
    r, c, p = fixture()
    calls = []

    def read():
        calls.append(True)
        return np.zeros((1080, 1920, 3), "B")

    s = SimpleNamespace(hud=read, atlas=SimpleNamespace(raster="plane"))
    monkeypatch.setattr(f, "pedals", lambda fr: False)
    monkeypatch.setattr(f, "arc_fraction", lambda fr: 0.77)
    monkeypatch.setattr(f, "register", lambda *a, **kw: p)
    q = f.confirm(s, r, c, pause=lambda dt: None, clock=iter([10.0, 11.0]).__next__)
    assert len(calls) == 2 and q.forward == pytest.approx(6.8)
    with pytest.raises(Uncertain, match="expired"):
        f.confirm(s, r, c, pause=lambda dt: None, clock=iter([10.0, 14.21]).__next__)
    monkeypatch.setattr(f, "pedals", lambda fr: True)
    with pytest.raises(Uncertain, match="hud_changed"):
        f.confirm(s, r, c, pause=lambda dt: None)


@pytest.mark.parametrize(
    "status",
    [
        "jump",
        "stall",
        "approaching_upright",
        "moving_start",
        "arrived",
        "at_rental",
        "panel_blocked",
    ],
)
def test_unrelated_stop_never_retried(monkeypatch, status):
    r, c, p = fixture()
    r["status"] = status
    monkeypatch.setattr(f, "trial", lambda *a, **kw: r)
    monkeypatch.setattr(f, "confirm", lambda *a, **kw: pytest.fail("unexpected"))
    out = f.follow(None, None, None, c.points, anchor=f.Anchor((0.0, 0.0), 0.0), execute=True)
    assert out["status"] == status and len(out["legs"]) == 1


def test_bounded_follow_keeps_failures(monkeypatch):
    r, c, p = fixture()
    seen = []

    def run(*a, **kw):
        seen.append((kw["anchor"], kw["limit"]))
        return r

    monkeypatch.setattr(f, "trial", run)
    q = f.rejoin(r, c, p, p)
    monkeypatch.setattr(f, "confirm", lambda *a, **kw: q)
    result = f.follow(
        None,
        None,
        None,
        c.points,
        anchor=f.Anchor((0.0, 0.0), 0.0),
        execute=True,
        clock=iter(i * 0.1 for i in range(28)).__next__,
    )
    assert len(result["transitions"]) == 2 and len(result["legs"]) == 3
    assert len(seen) == 3 and seen[0][1] > seen[1][1] > seen[2][1]
    assert seen[1][0] == q.anchor
    result = f.follow(None, None, None, c.points, anchor=f.Anchor((0.0, 0.0), 0.0), execute=False)
    assert len(result["legs"]) == 1


@pytest.mark.parametrize(
    "kw",
    [
        dict(limit=0),
        dict(limit=126),
        dict(limit=True),
        dict(rejoins=True),
        dict(rejoins=3),
        dict(rejoins=-1),
        dict(execute=1),
    ],
)
def test_invalid(kw):
    with pytest.raises(ValueError):
        f.follow(None, None, None, [], anchor=f.Anchor((0.0, 0.0), 0.0), **kw)


@pytest.mark.parametrize(
    "change", [{"source": "sky"}, {"source": "estimate"}, {"fine": 1.1}, {"score": -0.1}]
)
def test_unconfirmed_end_cannot_seed_next_leg(change):
    report, course, p = fixture()
    report["trace"][-1].update(change)
    with pytest.raises(Uncertain, match="walk_history"):
        f.rejoin(report, course, p, p)


def test_second_launch_refusal_preserves_first_leg(monkeypatch):
    report, course, p = fixture()
    n = []

    def changed(*a, **kw):
        n.append(1)
        if len(n) == 1:
            return report
        raise Uncertain("wrong_screen_menu")

    monkeypatch.setattr(f, "trial", changed)
    monkeypatch.setattr(f, "confirm", lambda *a, **kw: f.rejoin(report, course, p, p))
    args = (None, None, None, course.points)
    kw = dict(
        anchor=f.Anchor((0.0, 0.0), 0.0),
        execute=True,
        clock=iter(i * 0.1 for i in range(18)).__next__,
    )
    r = f.follow(*args, **kw)
    assert r["status"] == "lost_radar" and r["refusal"] == "wrong_screen_menu"
    assert len(n) == 2 and len(r["legs"]) == 1 and len(r["transitions"]) == 1
    assert r["legs"][0]["test"]["trial_state"] == "released"
    with pytest.raises(Uncertain, match="wrong_screen_menu"):
        f.follow(*args, **kw)


def test_bad_clock_after_release_never_restarts(monkeypatch):
    report, course, _ = fixture()
    monkeypatch.setattr(f, "trial", lambda *a, **kw: report)
    monkeypatch.setattr(f, "confirm", lambda *a, **kw: pytest.fail("unexpected"))
    r = f.follow(
        None,
        None,
        None,
        course.points,
        anchor=f.Anchor((0.0, 0.0), 0.0),
        execute=True,
        clock=iter([10.0, 10.1, float("nan"), 9.0]).__next__,
    )
    assert r["refusal"] == "walk_clock" and r["seconds"] is None and len(r["legs"]) == 1
