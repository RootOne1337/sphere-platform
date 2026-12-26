"""Pedestrian progress, lookahead and stop regressions using no device."""

import math
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot import black_russia_stride as nav
from scripts.pilot.black_russia_field import Pose
from scripts.pilot.black_russia_radar import Uncertain


def controller(**kw):
    return nav.Driver(
        None, [[0.0, 0.0], [8.0, 0.0], [20.0, 0.0], [38.0, 0.0]], nav.Anchor((0.0, 0.0), 0.0), **kw
    )


def pose(x, y=0.0, yaw=0.0):
    return Pose((x, y), yaw, 0.88, 0.85, 0.0)


def sample(d, seq, x, y=0.0, yaw=0.0, dt=330):
    return d.control(seq, seq * dt, pose(x, y, yaw))


def start(d):
    assert sample(d, 0, 0.0) == nav.PROBE
    assert sample(d, 1, 0.0) == nav.PROBE
    assert sample(d, 2, 0.0) == (0, 180)


def test_position_changes_should_change_the_stick():
    for y in (-0.7, 0.7):
        d = controller()
        start(d)
        cmd, period = sample(d, 3, 0.9, y)
        assert np.sign(cmd) == -np.sign(y)
        assert abs(cmd) <= 360 and period == 180


def test_adaptive_period_and_braking():
    d = controller()
    start(d)
    events = []
    for i in range(3, 40):
        item = sample(d, i, (i - 2) * 1.25)
        if item == nav.STOP:
            break
        events.append(item)
    assert d.status == "braking" and (0, 335) in events and events[-1][1] == 180


@pytest.mark.parametrize(
    "bad,why",
    [
        (pose(0.05, 3.0), "outside_corridor"),
        (pose(10.0), "jump"),
        (pose(0.1, yaw=15), "jump"),
        (pose(math.nan), "invalid_pose"),
    ],
)
def test_bad_observation_releases(bad, why):
    d = controller()
    start(d)
    assert d.control(3, 1030, bad) == nav.STOP and d.status == why


def test_blocked_position_differs_from_sideways_drift():
    for y, why in [(0.0, "no_displacement"), (1.46, "no_route_progress")]:
        d = controller()
        start(d)
        for i in range(3, 13):
            if sample(d, i, 0.05, y) == nav.STOP:
                break
        assert d.status == why


def test_loss_is_not_classified_as_no_motion(monkeypatch):
    empty = np.zeros((3, 1280), dtype=np.uint8)
    d = controller()
    monkeypatch.setattr(nav, "register", lambda *a, **k: pose(0.0))
    for i in range(3):
        d(i, 250 * i, None, empty)

    def lost(*a, **k):
        raise Uncertain("blank")

    monkeypatch.setattr(nav, "register", lost)
    assert d(3, 750, None, empty) == (0, 170)
    assert d(4, 930, None, empty) == nav.STOP and d.status == "lost_radar"
    assert d(5, 1150, None, empty) == nav.STOP


@pytest.mark.parametrize(
    "reason,delay,want",
    [
        ("little_detail", 197, (-661, 170)),
        ("little_detail", 265, nav.STOP),
        ("ambiguous_hud_arrow", 197, nav.STOP),
    ],
)
def test_one_missing_tile_after_a_strong_winter_fit(monkeypatch, reason, delay, want):
    empty = np.zeros((3, 1280), dtype=np.uint8)
    d = controller()
    monkeypatch.setattr(nav, "register", lambda *a, **k: Pose((0.0, 0.0), 0.0, 0.86, 0.83, 0.0))
    for i in range(3):
        d(i, 190 * i, None, empty)
    d.last = -661

    def fail(*a, **k):
        raise Uncertain(reason)

    monkeypatch.setattr(nav, "register", fail)
    assert d(3, 380 + delay, None, empty) == want
    assert d(4, 550 + delay, None, empty) == nav.STOP


def test_probe_has_no_input_and_ends(monkeypatch):
    d = controller(probe=True)
    monkeypatch.setattr(nav, "register", lambda *a, **k: pose(0.0))
    assert [d(i, 240 * i, None, np.zeros((3, 1280), dtype="u1")) for i in range(5)] == [
        nav.PROBE
    ] * 4 + [nav.STOP]
    assert d.status == "probe_only"


def test_no_stale_camera_frame_or_unknown_start():
    with pytest.raises(Uncertain):
        nav.Driver(None, [[0, 0], [20, 0]], nav.Anchor((30, 0), 0))
    d = controller()
    assert d(1, 100, None, None) == nav.STOP and d.status == "stale_frame"
    with pytest.raises(Uncertain, match="wrong_device"):
        nav.trial(
            SimpleNamespace(game=SimpleNamespace(adb=["adb", "-s", "a"])),
            "adb",
            "b",
            [[0, 0], [20, 0]],
        )


def test_braking_does_not_count_as_arrival(monkeypatch):
    class Session:
        def hud(self):
            return np.zeros((1080, 1920, 3), "u1")

    monkeypatch.setattr(nav.time, "sleep", lambda t: None)
    d = controller()
    d.pose = pose(36.8)
    it = iter([pose(37.8), pose(38.1)])
    monkeypatch.setattr(nav, "register", lambda *a, **k: next(it))
    assert nav.check_finish(d, Session())[1] == pytest.approx(0.1)
    it = iter([pose(37.8), pose(38.8)])
    with pytest.raises(Uncertain, match="not_stopped"):
        nav.check_finish(d, Session())


def _terminal_trial(
    monkeypatch,
    states,
    *,
    panel="scooter_counter",
    at_rest="scooter_counter",
    score=0.82,
    fine=0.84,
    release="released",
):
    states = iter(states)
    events = []

    def hud():
        if events:
            events.append("finish")
            raise Uncertain("wrong_screen_" + at_rest)
        events.append("initial")

    def see():
        state = next(states)
        events.append(state)
        return SimpleNamespace(state=state)

    def walk(adb, serial, guard, driver, **kwargs):
        start(driver)
        for i in range(1, 11):
            cmd = driver.control(i + 2, (i + 2) * 330, Pose((0.8 * i, 0.1), 0, score, fine, 0))
        assert cmd == nav.STOP and driver.status == "braking"
        events.append("release")
        return {"trial_state": release}

    confirm = nav.confirm_arrival
    monkeypatch.setattr(nav, "sample", walk)
    monkeypatch.setattr(nav.time, "sleep", events.append)
    monkeypatch.setattr(
        nav,
        "confirm_arrival",
        lambda r, p, read: confirm(r, p, read, pause=events.append),
    )
    game = SimpleNamespace(adb=["offline", "-s", "test"], guard=None, see=see)
    session = SimpleNamespace(game=game, atlas=SimpleNamespace(raster=None), hud=hud)
    result = nav.trial(
        session,
        "offline",
        "test",
        [(0, 0), (9, 0)],
        execute=True,
        anchor=nav.Anchor((0, 0), 0),
        arrival=panel,
    )
    return result, events


@pytest.mark.parametrize(
    "target,status,score,first",
    [
        ("scooter_counter", "at_rental", 0.8, ["world_hud"]),
        ("scooter_counter", "at_rental", 0.68, []),
        ("dealership", "at_dealership", 0.8, ["world_hud"]),
    ],
)
def test_requested_panel_appears_during_coast_down(monkeypatch, target, status, score, first):
    r, events = _terminal_trial(
        monkeypatch, [*first, target, target], panel=target, at_rest=target, score=score
    )
    assert r["status"] == status
    assert r["motion_status"] == "wrong_screen_" + target
    assert r["arrival_panel"] == r["arrival_requested"] == target
    assert events == ["initial", "release", *first, 0.62, "finish", target, 0.24, target]


def test_immediate_confirmation_does_not_request_more_frames(monkeypatch):
    target = "scooter_counter"
    r, events = _terminal_trial(monkeypatch, [target, target])
    assert r["status"] == "at_rental" and r["motion_status"] == "braking"
    assert events == ["initial", "release", target, 0.24, target]


@pytest.mark.parametrize(
    "states,options",
    [
        ([], {"panel": None}),
        ([], {"release": "interrupted"}),
        ([], {"score": 0.64}),
        ([], {"score": 0.68, "fine": 0.72}),
        (["world_hud"], {"panel": "dealership"}),
        (["world_hud"], {"at_rest": "dim_or_transition"}),
        (["unknown"], {}),
        (["kiosk_empty"], {}),
        (["scooter_offer_0"], {}),
        (["scooter_counter", "world_hud"], {}),
        (["world_hud", "scooter_offer_100"], {}),
        (["world_hud", "scooter_counter", "unknown"], {}),
    ],
)
def test_never_retry_over_an_interruption_or_replace_a_mismatched_dialog(
    monkeypatch, states, options
):
    r, events = _terminal_trial(monkeypatch, states, **options)
    assert r["status"] == "wrong_screen_" + options.get("at_rest", "scooter_counter")
    assert "arrival_panel" not in r and events.count("finish") == 1
    assert [s for s in events if s in states] == states
