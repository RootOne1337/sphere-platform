import numpy as np
import pytest

from scripts.pilot.black_russia_pedals import active, pedals, verify_release
from scripts.pilot.black_russia_session import BOOT, BoundDevice

ID = "00000001-1234-1234-1234-123400000001"


def test_empty_tank_needs_both_stopped_engine_and_a_single_zero():
    from scripts.pilot.black_russia_pedals import out_of_fuel

    im = sample(False)
    im[946:957, 831:840] = 244
    im[948:955, 833:838] = 90
    im[953:954, 833:834] = 244
    im[1005:1025, 969:989] = [42, 195, 34]
    assert not out_of_fuel(im)
    im[1005:1025, 969:989] = [43, 39, 212]
    assert out_of_fuel(im)
    im[946:957, 822:827] = 244
    assert not out_of_fuel(im)
    im[946:957, 822:827] = 0
    im[950:952, 831:840] = 250
    assert not out_of_fuel(im)
    assert not out_of_fuel(im[:700])


def sample(green, controls=True):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    if controls:
        frame[905:983, 1774:1816] = 245
        frame[930:973, 1528:1628] = 238
    if green:
        y, x = np.mgrid[-86:87, -86:87]
        frame[865:1038, 1705:1878][(x * x + y * y >= 82 * 82) & (x * x + y * y <= 84 * 84)] = [
            57,
            174,
            83,
        ]
    return frame


class Game:
    def __init__(self, *lit):
        self.binding = BoundDevice(37, ID)
        self.boot = ID
        self.commands = []
        self.states = iter(lit)
        self.pid = ""

    def shell(self, cmd):
        if cmd == BOOT:
            return self.boot
        if cmd == "pidof com.br.top || true":
            return self.pid
        self.commands.append(cmd)
        return ""

    def guard(self):
        self.binding.verify(self.boot)

    def snapshot(self):
        return sample(next(self.states))


def check(game, **kw):
    return verify_release(game, pause=lambda t: None, **kw)


def test_legacy_or_unbound_ride_module_rejected(monkeypatch):
    from scripts.pilot import black_russia_transport as transport

    with pytest.raises(transport.TrialError, match="bound_ride_required"):
        transport.require_throttle_guard(["adb"], "serial")
    dev = BoundDevice(37, ID)
    for code in (10300, 10301, 10302, 10303, 10304, 10305, 10306):
        reply = f"package:com.sphereplatform.pilot.stridetest versionCode:{code}\r\n".encode()
        monkeypatch.setattr(transport.sp, "check_output", lambda *a, **kw: reply)
        if code == 10306:
            transport.require_throttle_guard(["adb", "-t", "37"], dev)
        else:
            with pytest.raises(transport.TrialError, match="throttle_guard_required"):
                transport.require_throttle_guard(["adb", "-t", "37"], dev)


def test_native_ring_and_foreground_geometry():
    icon = sample(True)
    assert active(icon) and pedals(icon)
    icon[865:951, 1705:1878] = 0
    assert not active(icon)
    missing = sample(True, controls=False)
    assert not pedals(missing)
    with pytest.raises(ValueError):
        active(icon[::2, ::2])


@pytest.mark.parametrize(
    "lights,state",
    [
        ((True, False, False), "off"),
        ((False, False), "off"),
        ((True, False, True), "unverified"),
        ((True, True), "game_stopped"),
        ((False, True, True), "game_stopped"),
    ],
)
def test_trip_requires_confirmation(lights, state):
    g = Game(*lights)
    assert check(g) == state
    assert g.commands == (["am force-stop com.br.top"] if state == "game_stopped" else [])


def test_device_detected_latch_requires_same_boot():
    g = Game()
    g.boot = ID[:-1] + "2"
    assert check(g, trip=True) == "unverified"
    assert g.commands == []
    g.binding = None
    assert check(g, trip=True) == "unbound"
    assert g.commands == []


@pytest.mark.parametrize(
    "focus,build,expected",
    [
        ("com.br.top", 1643, "game_stopped"),
        ("other", 1643, "unverified"),
        ("com.br.top", 1641, "unverified"),
    ],
)
def test_network_loss_cannot_hide_a_latched_trip_or_chase_a_new_target(focus, build, expected):
    from scripts.pilot.black_russia_flow import Halt

    class Offline(Game):
        uid = 12345

        def guard(self):
            raise Halt("unverified_vpn")

        def shell(self, cmd):
            if cmd.startswith("pm list packages"):
                return "package:com.br.top versionCode:1643 uid:12345"
            if cmd.startswith("dumpsys"):
                return f"mCurrentFocus=Window{{abc u0 {focus}/test}}"
            return super().shell(cmd)

    g = Offline()
    g.build = build
    assert check(g) == "unverified"
    assert check(g, trip=True) == expected
    assert g.commands == (["am force-stop com.br.top"] if expected == "game_stopped" else [])


def test_a_failed_stop_is_not_confirmed_or_repeated():
    g = Game()
    g.pid = "126"
    assert check(g, trip=True) == "stop_unconfirmed"
    assert g.commands == ["am force-stop com.br.top"]


def test_non_game_pixels_cannot_authorise_a_stop():
    g = Game()
    g.snapshot = lambda: sample(True, controls=False)
    assert check(g) == "unverified" and not g.commands
