"""Replay prologue observations without launching a game or issuing Android inputs."""

import subprocess

import pytest

pytest.importorskip("numpy")
pytest.importorskip("cv2")
from scripts.pilot.black_russia_prologue import exit_once, guarded_route  # noqa: E402

SIZE = (1920, 1080)
TUTORIAL = "tutorial_visible"
RESTART = "quest_restart_selected"
EXIT = "quest_stop_selected"
EVENT = "event_center"
WORLD = "world_hud"


class Replay:
    def __init__(self, *states, size=SIZE):
        self.steps = iter(states)
        self.size = size
        self.taps = []
        self.now = 0

    def observe(self):
        value = next(self.steps)
        return value if isinstance(value, tuple) else (value, self.size)

    def tap(self, x, y):
        self.taps.append((x, y))

    def delay(self, elapsed):
        self.now += elapsed

    def run(self):
        return exit_once(self, enabled=True, clock=lambda: self.now, delay=self.delay)


def test_open_then_select_second_row_before_confirming_and_wait_through_intro():
    device = Replay(
        TUTORIAL, TUTORIAL, TUTORIAL, RESTART, RESTART, EXIT, EXIT, "unknown", EVENT, EVENT, WORLD
    )
    assert device.run()["outcome"] == "world_hud_observed"
    assert device.taps == [(1851, 67), (917, 547), (822, 633), (1840, 57)]


def test_already_selected_stays_selected_at_720p():
    device = Replay(EXIT, EXIT, WORLD, size=(1280, 720))
    assert device.run()["outcome"] == "world_hud_observed"
    assert device.taps == [(548, 422)]


@pytest.mark.parametrize(
    "stage",
    [
        "disconnected_banner",
        "guest_lobby",
        "unknown",
        "other_quest_menu",
        "ambiguous_overlay",
        "quest_selection_unclear",
        WORLD,
        EVENT,
    ],
)
def test_unrelated_or_uncertain_state_cannot_send_input(stage):
    device = Replay(stage)
    assert device.run()["actions"] == []
    assert not device.taps


def test_observation_is_default():
    device = Replay(EXIT)
    assert exit_once(device)["actions"] == []
    assert not device.taps


@pytest.mark.parametrize(
    "changed", [RESTART, "disconnected_banner", "unknown", (EXIT, (1280, 720))]
)
def test_changed_selection_or_resolution_stops_before_confirmation(changed):
    device = Replay(EXIT, changed)
    assert device.run()["outcome"] == "unstable"
    assert not device.taps


def test_highlight_never_moves_and_no_blind_second_click():
    device = Replay(*([RESTART] * 24))
    assert device.run()["outcome"] == "unconfirmed"
    assert device.taps == [(917, 547)]


def test_disconnect_after_tap_does_not_trigger_another_click():
    device = Replay(RESTART, RESTART, "disconnected_banner")
    assert device.run()["outcome"] == "unexpected_screen"
    assert len(device.taps) == 1


def test_input_timeout_is_never_replayed():
    device = Replay(TUTORIAL, TUTORIAL)

    def interrupted(x, y):
        device.taps.append((x, y))
        raise subprocess.TimeoutExpired("input", 9)

    device.tap = interrupted
    with pytest.raises(subprocess.TimeoutExpired):
        device.run()
    assert len(device.taps) == 1


def test_require_tunnel_and_blocked_fallback():
    route = "dev tun0 table 111"
    table = "default dev tun0 scope link metric 10\nblackhole default metric 32760"
    v6 = "unreachable default dev lo"
    assert guarded_route(route, table, v6)
    assert not guarded_route("dev wlan0 table 111", table, v6)
    assert not guarded_route(route, table.splitlines()[0], v6)
    assert not guarded_route(route, table, "default dev wlan0")
