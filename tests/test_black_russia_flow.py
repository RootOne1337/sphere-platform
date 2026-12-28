"""State transition tests use no emulator, production connection or real account."""

import re
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot import black_russia_screens
from scripts.pilot.black_russia_flow import (
    ROUTES,
    Halt,
    Seen,
    auth,
    consistent_map,
    destination,
    do_step,
    enter,
    exact_line,
    key_position,
    verify_route,
)
from scripts.pilot.black_russia_screens import PATCH_FRAMES, TEMPLATES, Screens


class Replay:
    def __init__(self, *stages):
        self.stages = list(stages)
        self.t = 0.0
        self.pressed = []
        self.trace = []

    def see(self):
        self.advance(0.1)
        it = self.stages[0]
        if len(self.stages) > 1 and self.t >= self.stages[1][0]:
            it = self.stages.pop(1)
            self.stages[0] = it
        self.trace.append(it[1])
        return Seen(
            it[1],
            (900, 600, 1000, 700) if it[1] in ("guest_option_visible", "session_expired") else None,
        )

    def advance(self, seconds):
        self.t += seconds

    def run(self, **flags):
        return enter(self, pause=self.advance, clock=lambda: self.t, **flags)

    def press(self, xy):
        self.pressed.append(xy)


def test_winter_port_overlays_only_dismiss_the_exact_windows():
    r = Replay(
        (0, "guest_lobby"),
        (2, "spawn_station"),
        (5, "world_hud"),
        (9, "pass_offer"),
        (13, "kiosk_empty"),
        (17, "world_hud"),
    )
    assert r.run()["outcome"] == "world_ready"
    assert r.pressed == [(1603, 966), (960, 980), (1841, 56), (1440, 308)]
    r = Replay((0, "pass_offer"), (3, "ambiguous_overlay"))
    assert r.run()["outcome"] == "ambiguous_overlay"
    assert r.pressed == [(1841, 56)]


def test_returning_guest_skips_registration_and_transient_world():
    r = Replay(
        (0, "guest_lobby"),
        (2, "unknown"),
        (10, "world_hud"),
        (12, "dim_or_transition"),
        (22, "world_hud"),
    )
    result = r.run()
    assert result["outcome"] == "world_ready" and result["seconds"] >= 34
    assert r.pressed == [(1603, 966)]


@pytest.mark.parametrize("chosen", ["spawn_station", "spawn_last"])
def test_only_confirm_the_already_highlighted_entry(chosen):
    r = Replay((0, "guest_lobby"), (2, "unknown"), (5, chosen), (8, "world_hud"))
    assert r.run()["outcome"] == "world_ready"
    assert r.pressed == [(1603, 966), (960, 980)]


def test_scrolled_or_covered_spawn_selector_is_not_pressed():
    for state in ("spawn_scrolled", "unknown", "spawn_pending"):
        r = Replay((0, state))
        assert r.run(timeout=5)["outcome"] != "world_ready"
        assert not r.pressed


def test_new_player_requires_separate_decisions():
    for k in (
        "guest_option_visible",
        "session_expired",
        "create_guest",
        "starter_skin",
        "tutorial_visible",
    ):
        d = Replay((0, k))
        assert "required" in d.run()["outcome"]
        assert not d.pressed
    r = Replay((0, "guest_option_visible"), (2, "create_guest"))
    assert r.run(guest=True)["outcome"] == "guest_decision_required"
    assert r.pressed == [(950, 650)]


def test_fresh_entry_expired_page_and_confirm_actual_prologue_stop():
    r = Replay(
        (0, "guest_option_visible"),
        (2, "session_expired"),
        (4, "guest_option_visible"),
        (6, "create_guest"),
        (9, "starter_skin"),
        (11, "world_hud"),
        (12, "unknown"),
        (26, "tutorial_visible"),
        (28, "quest_restart_selected"),
        (30, "quest_stop_selected"),
        (32, "dim_or_transition"),
        (45, "event_center"),
        (47, "registration_notice"),
        (52, "winter_notice"),
        (57, "world_hud"),
    )
    out = r.run(guest=True, create=True, exit_prologue=True)
    assert out["outcome"] == "world_ready"
    assert r.pressed == [(950, 650)] * 3 + [
        (962, 715),
        (1480, 1004),
        (1851, 67),
        (917, 547),
        (822, 633),
        (1840, 57),
        (1894, 292),
        (1894, 292),
    ]


def test_second_expiry_does_not_repeat():
    r = Replay(
        (0, "guest_option_visible"),
        (2, "session_expired"),
        (4, "guest_option_visible"),
        (6, "session_expired"),
    )
    assert r.run(guest=True)["outcome"] == "no_repeat"
    assert len(r.pressed) == 3


@pytest.mark.parametrize(
    "reason",
    ["quest_selection_unclear", "disconnected_banner", "other_quest_menu", "ambiguous_overlay"],
)
def test_uncertainty_stops_immediately(reason):
    r = Replay((0, reason))
    assert r.run(guest=True, create=True, exit_prologue=True)["outcome"] == reason
    assert not r.pressed


def test_no_tap_loop_or_progress_when_nothing_happens():
    r = Replay((0, "guest_lobby"))
    assert r.run(timeout=18)["outcome"] == "timeout"
    assert r.pressed == [(1603, 966)]
    r = Replay((0, "unknown"))
    assert r.run(timeout=5)["outcome"] == "timeout" and not r.pressed
    r = Replay((0, "tutorial_visible"), (2, "world_hud"))
    assert r.run(exit_prologue=True)["outcome"] == "unexpected_screen"
    assert len(r.pressed) == 1


def test_step_requires_two_stable_frames_before_and_after():
    r = Replay((0, "world_hud"), (1, "unknown"), (2, "map"))
    assert do_step(r, "map", clock=lambda: r.t, pause=r.advance) == "map"
    assert r.pressed == [(154, 143)] and r.trace[-2:] == ["map", "map"]
    for first in ("registration_notice", "unknown", "world_hud"):
        r = Replay((0, first), (0.2, "keyboard"))
        with pytest.raises(Halt):
            do_step(r, "phone", clock=lambda: r.t, pause=r.advance)
        assert not r.pressed


def test_only_measured_routes():
    assert not {"donate", "store", "shop", "sell", "reward", "email", "register"} & ROUTES.keys()
    for r in ROUTES.values():
        for state, v in r.items():
            if state in {"pass_offer", "kiosk_empty"}:
                assert state in PATCH_FRAMES and len(PATCH_FRAMES[state]) == 4
                x, y, X, Y = PATCH_FRAMES[state][1]
                assert x < v.point[0] < X and y < v.point[1] < Y
            else:
                assert state in TEMPLATES or state in {"world_hud", "event_center"}
            assert v.point and v.targets
            assert 0 < v.point[0] < 1920 and 0 < v.point[1] < 1080


def test_auth_rejects_empty_or_out_of_view():
    assert auth("auth_page", b"<hierarchy />").state == "auth_unresolved"
    with pytest.raises(Halt):
        Seen("guest_option_visible", (20, 30, 2190, 80)).center()


def test_mark_requires_consistent_empty_map_and_visible_destination():
    data = dict(
        screen="map_open", valid=True, xy=[50.0, -50.0], player_px=[500.0, 600.0], px_per_m=0.5
    )
    assert destination(consistent_map(data, data), [250.0, 50.0]) == (600, 550)
    for value in (None, [], (51, 48), (-3000, 3500), (float("nan"), 50.0)):
        with pytest.raises(Halt):
            destination(data, value)
    for change in (
        dict(screen="map_tracking"),
        dict(valid=False),
        dict(xy=[60, -50]),
        dict(player_px=[550, 599]),
        dict(px_per_m=0.7),
        dict(marker_xy=[50, 34]),
    ):
        with pytest.raises(Halt):
            consistent_map(data, {**data, **change})
    with pytest.raises(Halt):
        destination({**data, "screen": "map_tracking"}, [250.0, 50.0])


def test_chat_does_not_submit_unmatched_or_extra_text():
    ref = np.zeros((1080, 1920), dtype=np.uint8)
    assert exact_line(ref, None)
    assert not exact_line(ref, ref)
    ref[618:640, 17:130] = 250
    assert exact_line(ref, ref) and not exact_line(ref, None)
    for x in (20, 100, 147, 1670):
        wrong = ref.copy()
        wrong[615:646, x : x + 12] ^= 255
        assert not exact_line(wrong, ref)
    assert key_position("/") == (96, 1032)
    assert key_position("m") == (1536, 935)
    with pytest.raises(Halt):
        key_position(" ")


def test_route_package_lookalikes_and_foreground():
    lines = (
        "package:com.br.top versionCode:1641 uid:10001\n"
        "192.0.2.1 dev tun0 table 10222 src test\n"
        "default dev tun0 scope link\nblackhole default\nunreachable default\n"
        "mCurrentFocus=Window{u u0 com.br.top/Main}\n"
    )
    verify_route(lines, 10001, 10222, focus=True)
    patch = lines.replace("1641", "1643")
    verify_route(patch, 10001, 10222, focus=True, build=1643)
    for wrong, build in [
        (patch, 1641),
        (lines, 1643),
        (lines.replace("1641", "1642"), 1642),
        (patch + lines.splitlines()[0] + "\n", 1643),
    ]:
        with pytest.raises(Halt, match="build_or_uid_changed"):
            verify_route(wrong, 10001, 10222, focus=True, build=build)
    for original in (
        "1641",
        "10001",
        "10222",
        "u0 com.br.top/",
        "unreachable",
        "blackhole",
        "default dev tun0",
    ):
        with pytest.raises(Halt):
            verify_route(lines.replace(original, "missing"), 10001, 10222, focus=True)
    with pytest.raises(Halt):
        verify_route(lines * 2, 10001, 10222, focus=True)


@pytest.mark.parametrize("name", ["content_patch_required", "launcher_update_required"])
def test_updates_do_not_trigger_login_or_approval(name):
    step = SimpleNamespace(see=lambda: Seen(name))
    result = enter(step, guest=True)
    assert result["outcome"] == name and result["actions"] == []


def test_overlay_priority_and_dim_transition(monkeypatch):
    s = Screens.__new__(Screens)
    s.base = SimpleNamespace(tutorial=None, disconnected=None, panels={})
    monkeypatch.setattr(black_russia_screens, "inspect", lambda *a, **kw: {"state": "world_hud"})
    image = np.zeros((1080, 1920), np.uint8)
    groups = (
        ({"registration_notice"}, "dim_or_transition"),
        ({"map_guide", "map"}, "map_guide"),
        ({"phone", "phone_guide_nav"}, "phone_guide_nav"),
        ({"menu", "registration_notice"}, "menu"),
        ({"menu", "gps"}, "ambiguous_overlay"),
        ({"keyboard", "registration_notice"}, "keyboard"),
    )
    for source, expected in groups:
        s.matches = lambda x, source=source: source.copy()
        assert s.classify(image) == expected
    with pytest.raises(ValueError):
        s.classify(image[::2])


def test_light_normalization_requires_both_close_and_button():
    from scripts.pilot.black_russia_screens import Patch

    src = np.zeros((1080, 1920), dtype=np.uint8)
    rng = np.random.default_rng(42)
    crops = []
    for x in (100, 200, 300):
        src[50:100, x : x + 75] = rng.integers(30, 140, (50, 75), dtype=np.uint8)
        crops.append(Patch((x, 50, x + 75, 100), src[50:100, x : x + 75].copy()))
    sc = Screens.__new__(Screens)
    sc.patches = {"registration_notice": crops}
    src[40:110, 300:375] += np.linspace(0, 115, 75, dtype=np.uint8)
    assert crops[-1].strength(src) < 0.80 and crops[-1].lettering(src) > 0.865
    assert sc.matches(src) == {"registration_notice"}
    src[:, 200:275] = 0
    assert not sc.matches(src)


def test_templates_have_sampleable_crops():
    for name, (stem, *rects) in TEMPLATES.items():
        assert re.fullmatch(r"[a-z0-9_-]+", stem) and len(rects) >= 2, name
        for x, y, X, Y in rects:
            assert 5 <= x < X <= 1915 and 5 <= y < Y <= 1075


def test_chat_cursor_in_reference_can_blink_without_consuming_the_letter_budget():
    ref = np.zeros((1080, 1920), dtype=np.uint8)
    ref[618:640, 17:247] = 255
    showing = ref.copy()
    showing[606:665, 249] = 255
    off = ref.copy()
    off[618, 29:40] = 0
    assert exact_line(showing, ref)
    assert exact_line(off, showing)
    assert exact_line(showing, showing)
    assert exact_line(ref, showing)
    wrong = off.copy()
    wrong[617:641, 110:119] ^= 255
    assert not exact_line(wrong, showing)
    assert not exact_line(wrong, ref)


@pytest.mark.parametrize(
    "x,y,w,h",
    [
        (250, 635, 4, 4),
        (248, 610, 2, 30),
        (249, 606, 1, 25),
        (251, 608, 3, 58),
        (400, 628, 1, 1),
        (1900, 638, 1, 1),
    ],
)
def test_chat_cursor_band_rejects_extra_ink_and_trailing_text(x, y, w, h):
    ref = np.zeros((1080, 1920), dtype=np.uint8)
    ref[617:642, 16:247] = 255
    wrong = ref.copy()
    wrong[y : y + h, x : x + w] = 255
    assert not exact_line(wrong, ref)
    ref[606:665, 249] = 255
    assert not exact_line(wrong, ref)


def test_chat_cursor_does_not_legitimise_an_invalid_or_too_long_template():
    ref = np.zeros((1080, 1920), dtype=np.uint8)
    ref[615:625, 17:72] = 255
    ref[607:666, 74] = 255
    assert not exact_line(ref, ref)
    ref[613:638, 17:100] = 255
    ref[607:666, 241] = 255
    assert not exact_line(ref, ref)


def test_247_dialog_and_receipt_never_authorize_movement(monkeypatch):
    from scripts.pilot.black_russia_screens import MODALS, Patch

    screen = Screens.__new__(Screens)
    screen.base = SimpleNamespace(tutorial=None, disconnected=None, panels={})
    monkeypatch.setattr(black_russia_screens, "inspect", lambda *a, **kw: {"state": "world_hud"})
    rng = np.random.default_rng(772)
    image = rng.integers(10, 248, (1080, 1920), dtype=np.uint8)
    patches = []
    for rect in PATCH_FRAMES["store_247"][1:]:
        x, y, X, Y = rect
        patches.append(Patch(rect, image[y:Y, x:X].copy()))
    miss = SimpleNamespace(strength=lambda gray: 0.0, lettering=lambda gray: 0.0)
    screen.patches = {k: [miss] for k in MODALS}
    screen.patches["registration_notice"] = [miss] * 3
    screen.patches["store_247"] = patches
    # Every item label and the active row can change. They say nothing
    # about whether it's OK to start moving.
    image[85:940, 607:1310] = 100
    assert screen.classify(image) == "store_247"
    image[952:1051, 608:1308] = 90
    assert screen.classify(image) == "ambiguous_overlay"
    image[20:84, 605:860] = 128
    assert screen.classify(image) == "world_hud"
    del screen.patches["store_247"]
    assert screen.classify(image) == "world_hud"


def test_247_does_not_purchase_or_dismiss_on_reentry():
    r = Replay((0, "store_247"))
    result = r.run(guest=True, create=True)
    assert result["outcome"] == "store_247"
    assert not r.pressed
