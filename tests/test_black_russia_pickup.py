from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot import black_russia_screens
from scripts.pilot.black_russia_pickup import OFFERS, PANELS, confirm_arrival, modal_hits
from scripts.pilot.black_russia_screens import Screens


@pytest.mark.parametrize(
    "first,second,expected",
    [
        ("kiosk_empty", "kiosk_empty", "panel_blocked"),
        ("kiosk_empty", "world_hud", "no_displacement"),
        ("kiosk_empty", "scooter_counter", "no_displacement"),
        ("scooter_counter", "scooter_counter", "no_displacement"),
    ],
)
def test_blockage_at_shop_is_not_rental_arrival(first, second, expected):
    stopped = dict(report(), status="no_displacement", length=47)
    checks = iter([first, second])
    actual = confirm_arrival(stopped, "scooter_counter", lambda: next(checks), pause=lambda _: None)
    assert actual["status"] == expected
    assert "arrival_panel" not in actual
    if expected == "panel_blocked":
        assert actual["motion_status"] == "no_displacement"
        assert actual["blocking_panel"] == "kiosk_empty"
    else:
        assert actual is stopped


def test_unreleased_joystick_must_not_probe_for_a_modal():
    stopped = dict(report(), status="no_displacement", test={"trial_state": "unknown"})
    assert (
        confirm_arrival(stopped, "scooter_counter", lambda: pytest.fail("joystick not released"))
        is stopped
    )


def report():
    return dict(
        status="ambiguous_hud_arrow",
        length=35.069,
        trace=[dict(s=33.609, off=0.174, score=0.987, fine=0.958)],
        test={"trial_state": "released"},
    )


@pytest.mark.parametrize(
    ("panel", "status"), [("scooter_counter", "at_rental"), ("dealership", "at_dealership")]
)
def test_panel_twice_after_release_keeps_original_motion_status(panel, status):
    events = []
    r = report()
    out = confirm_arrival(r, panel, lambda: events.append("read") or panel, pause=events.append)
    assert out["status"] == status
    assert out["motion_status"] == r["status"] == "ambiguous_hud_arrow"
    assert events == ["read", 0.24, "read"]


@pytest.mark.parametrize(
    "changes",
    [
        {"length": 90},
        {"trace": []},
        {"test": {}},
        {"status": "interrupted"},
        {"status": "jump"},
        {"status": "approaching_upright"},
        {"status": "probe_only"},
        {"status": "turn_too_sharp"},
    ],
)
def test_no_query_when_ineligible(changes):
    r = dict(report(), **changes)
    assert confirm_arrival(r, "scooter_counter", lambda: pytest.fail("unexpected capture")) is r


@pytest.mark.parametrize(
    "key,value", [("off", 1.33), ("fine", 0.1), ("s", float("nan")), ("s", 38)]
)
def test_bad_proximity_or_pose(key, value):
    r = report()
    r["trace"][-1][key] = value
    assert confirm_arrival(r, "scooter_counter", lambda: pytest.fail("unexpected capture")) is r


def test_dialog_opens_during_last_native_observation():
    exact = dict(
        report(),
        status="wrong_screen_scooter_counter",
        length=14.548,
        trace=[dict(s=13.553, off=0.167, score=0.68, fine=0.812)],
    )
    for changes, expected in [
        ({}, True),
        ({"status": "wrong_screen_dealership"}, False),
        ({"status": "lost_radar"}, False),
        ({"length": 16}, False),
        ({"test": {}}, False),
    ]:
        r = dict(exact, **changes)
        checks = []
        result = confirm_arrival(
            r,
            "scooter_counter",
            lambda: checks.append(1) or "scooter_counter",
            pause=lambda _: None,
        )
        if expected:
            assert len(checks) == 2 and result["status"] == "at_rental"
            assert result["motion_status"] == "wrong_screen_scooter_counter"
        else:
            assert not checks and result is r
    states = iter(["scooter_counter", "scooter_offer_0"])
    assert (
        confirm_arrival(exact, "scooter_counter", lambda: next(states), pause=lambda _: None)
        is exact
    )


def test_wrong_or_temporary_modal_is_not_arrival():
    for states in [
        ["scooter_counter", "unknown"],
        ["scooter_offer_0"],
        ["dealer"],
        ["disconnected_banner"],
    ]:
        r = report()
        assert (
            confirm_arrival(r, "scooter_counter", lambda: states.pop(0), pause=lambda x: None) is r
        )
    with pytest.raises(ValueError, match="unsupported_arrival"):
        confirm_arrival(report(), "scooter_offer_0", lambda: None)


@pytest.mark.parametrize(
    "free,paid,label",
    [(1.0, 0.2, "0"), (0.45, 0.98, "100"), (0.91, 0.1, "unknown"), (0.99, 0.99, "unknown")],
)
def test_price_requires_dialog_digit_and_suffix(free, paid, label):
    def score(p):
        return SimpleNamespace(strength=lambda gray: p)

    patches = {
        "scooter_offer_0": [score(1), score(free)],
        "scooter_offer_100": [score(paid), score(1)],
    }
    assert modal_hits(set(), None, patches) == set()
    assert modal_hits({"scooter_offer"}, None, patches) == {"scooter_offer_" + label}
    assert modal_hits({"scooter_offer"}, None, {}) == {"scooter_offer_unknown"}


def test_optional_panels_use_original_size(monkeypatch, tmp_path):
    source = np.random.default_rng(42).integers(0, 255, (1080, 1920), dtype=np.uint8)
    monkeypatch.setattr(black_russia_screens, "frame", lambda _: source)
    monkeypatch.setattr(black_russia_screens, "TEMPLATES", {})
    monkeypatch.setattr(black_russia_screens, "inspect", lambda *a, **kw: {"state": "world_hud"})
    base = SimpleNamespace(tutorial=None, disconnected=None, panels={})
    assert not Screens(tmp_path, base).matches(source)
    (tmp_path / (PANELS["scooter_counter"][0] + ".png")).touch()
    sc = Screens(tmp_path, base)
    assert sc.classify(source) == "scooter_counter"
    assert not sc.matches(np.zeros_like(source))
    monkeypatch.setattr(
        black_russia_screens, "inspect", lambda *a, **kw: {"state": "disconnected_banner"}
    )
    assert sc.classify(source) == "disconnected_banner"


def test_offer_digits_do_not_match_as_top_level_state(monkeypatch, tmp_path):
    source = np.random.default_rng(19).integers(0, 255, (1080, 1920), dtype=np.uint8)
    monkeypatch.setattr(black_russia_screens, "frame", lambda _: source)
    monkeypatch.setattr(black_russia_screens, "TEMPLATES", {})
    (tmp_path / (OFFERS["scooter_offer_0"][0] + ".png")).touch()
    sc = Screens(tmp_path, None)
    assert not sc.matches(source)


def edge_report():
    return dict(
        report(),
        status="approaching_upright",
        length=62.746,
        scene=[[77, 8437663, 1], [78, 8437858, 2]],
        trace=[
            dict(seq=75, ms=8437279, s=58.689, off=0.703, score=0.816, fine=0.613),
            dict(seq=76, ms=8437465, s=59.447, off=0.631, score=0.800, fine=0.566),
            dict(seq=77, ms=8437663, s=60.321, off=0.514, score=0.794, fine=0.554),
        ],
    )


def test_stable_rental_panel_following_last_column_warning():
    r = edge_report()
    events = []
    out = confirm_arrival(
        r, "scooter_counter", lambda: events.append(1) or "scooter_counter", pause=events.append
    )
    assert events == [1, 0.24, 1]
    assert out["status"] == "at_rental"
    assert out["motion_status"] == r["status"] == "approaching_upright"
    assert out["trace"] == r["trace"] and out["scene"] == r["scene"]
    for states in [
        ["world_hud", "world_hud"],
        ["scooter_counter", "unknown"],
        ["kiosk_empty"],
        ["scooter_counter", "scooter_offer_0"],
    ]:
        assert (
            confirm_arrival(r, "scooter_counter", lambda: states.pop(0), pause=lambda _: None) is r
        )


@pytest.mark.parametrize(
    "changes",
    [
        dict(score=0.62),
        dict(fine=0.54),
        dict(ms=8437664),
        dict(seq=73),
        dict(off=1.1),
        dict(s=58.6),
        dict(s=float("nan")),
        dict(score=float("inf")),
    ],
)
def test_counter_edge_rejects_bad_middle_measurement(changes):
    r = edge_report()
    r["trace"][1].update(changes)
    assert confirm_arrival(r, "scooter_counter", lambda: pytest.fail("unverified path")) is r


def test_counter_edge_requires_an_immediate_stop_at_requested_counter():
    sample = edge_report()
    for changes in [
        dict(test={"trial_state": "interrupted"}),
        dict(scene=[]),
        dict(length=63.4),
        dict(scene=[[77, 8437663, 1], [78, 8438100, 2]]),
        dict(scene=[[76, 8437465, 1], [78, 8437858, 2]]),
        dict(scene=[[77, 8437663, 1], [79, 8437858, 2]]),
        dict(trace=sample["trace"][1:]),
        dict(status="outside_corridor"),
    ]:
        r = dict(sample, **changes)
        assert confirm_arrival(r, "scooter_counter", lambda: pytest.fail("unexpected capture")) is r
    assert (
        confirm_arrival(sample, "dealership", lambda: pytest.fail("not the rental counter"))
        is sample
    )


def test_late_counter_edge_allows_one_settle_before_the_two_matches():
    r = edge_report()
    for states, expected in [
        (["world_hud", "scooter_counter", "scooter_counter"], "at_rental"),
        (["world_hud", "scooter_counter", "world_hud"], "approaching_upright"),
        (["world_hud", "unknown"], "approaching_upright"),
        (["unknown"], "approaching_upright"),
        (["world_hud", "kiosk_empty"], "approaching_upright"),
        (["scooter_offer_100"], "approaching_upright"),
    ]:
        pauses = []
        out = confirm_arrival(r, "scooter_counter", lambda: states.pop(0), pause=pauses.append)
        assert not states
        assert out["status"] == expected
        assert sum(pauses) <= 0.56
        if expected == "at_rental":
            assert pauses == [0.32, 0.24]
