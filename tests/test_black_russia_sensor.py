"""Tests for guarded on-demand capture. No device or client data needed."""

import struct
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot import black_russia_sensor as sensor
from scripts.pilot.black_russia_flow import Halt
from scripts.pilot.black_russia_radar import Uncertain


def packet():
    return struct.pack("<IIII", 1920, 1080, 1, 1) + b"\x01\x14\x20\xff" * (1920 * 1080)


def test_native_pixel_conversion_is_explicit():
    p = packet()
    image = sensor.parse_raw(p)
    assert image.shape == (1080, 1920, 3) and np.all(image[0, 0] == [32, 20, 1])
    for invalid in [p[:12], p[4:], p[:-1], bytes(len(p)), p + b"\n"]:
        with pytest.raises(Halt):
            sensor.parse_raw(invalid)


def test_non_game_frame_invalidates_previous_grant(monkeypatch):
    stamps = []
    g = SimpleNamespace(
        guard=lambda: stamps.append("checked"),
        read=lambda *a: packet(),
        screens=SimpleNamespace(classify=lambda a: "world_hud"),
        shell=lambda cmd: stamps.append("sent"),
    )
    session = sensor.Session(g, None, raw=True)
    session.hud()
    assert stamps == ["checked", "checked"]
    g.screens.classify = lambda a: "disconnected_banner"
    with pytest.raises(Uncertain, match="wrong_screen"):
        session.hud()
    with pytest.raises(Uncertain, match="stale_frame"):
        session.swipe(20, 30, 50, 80, 440)
    assert "sent" not in stamps


def test_last_image_is_single_use(monkeypatch):
    act = []
    game = SimpleNamespace(guard=lambda: None, shell=act.append)
    s = sensor.Session(game, None)
    monkeypatch.setattr(sensor.time, "monotonic", lambda: 10.0)
    for t in (None, 7.4):
        s.latest = t
        with pytest.raises(Uncertain):
            s.swipe(1, 2, 3, 4, 500)
    s.latest = 9.0
    s.swipe(1, 2, 3, 4, 500)
    with pytest.raises(Uncertain):
        s.swipe(1, 2, 3, 4, 500)
    assert act == ["input swipe 1 2 3 4 500"]


def test_partial_move_requests_fail_before_adb():
    for extra in (
        ["--execute"],
        ["--point", "4", "5"],
        ["--bounds", "1", "2", "3", "4"],
        ["--bounds", "nan", "2", "3", "4", "--point", "1", "2", "--execute"],
    ):
        with pytest.raises(SystemExit) as exc:
            sensor.main(["--adb", "unused", "--device", "unused", "--root", ".", *extra])
        assert exc.value.code == 2
