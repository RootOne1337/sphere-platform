"""The local emulator port is never an identity on its own."""

import pytest

from scripts.pilot.black_russia_session import (
    BOOT,
    BindingError,
    BoundDevice,
    adb_prefix,
    bind,
    selected_transport,
)

ID = "00000001-1234-1234-1234-123400000001"
DEV = "List of devices attached\r\nlocal0 device transport_id:46\nlocal device model:foo transport_id:49\n"


def probe(android="14", version="versionName=1.3.8-dev", boot=ID, last=DEV):
    called = []

    def read(cmd):
        called.append(cmd)
        if cmd[1:] == ["devices", "-l"]:
            return DEV if len(called) == 1 else last
        assert cmd[1:4] == ["-t", "49", "shell"]
        if cmd[4] == BOOT:
            return boot
        if cmd[4].startswith("getprop "):
            return android
        assert cmd[4].startswith("dumpsys package ")
        return version

    return bind("adb", "local", android="14", agent="1.3.8-dev", read=read)


def test_pins_one_transport_and_does_not_log_boot():
    dev = probe(version="  versionName=1.3.8-dev\r\r\n")
    assert adb_prefix("adb", dev) == ["adb", "-t", "49"]
    assert adb_prefix("adb", "local") == ["adb", "-s", "local"]
    assert ID not in repr(dev)
    dev.verify(ID + "\r\n")
    with pytest.raises(BindingError, match="android_boot_changed"):
        dev.verify(ID[:-1] + "2")


@pytest.mark.parametrize(
    "lines",
    [
        "",
        DEV + DEV,
        "local",
        "local unauthorized transport_id:3",
        "local offline transport_id:49",
        "local device model:transport_id:4",
        "local device transport_id:0",
        "local device transport_id:4 transport_id:7",
    ],
)
def test_missing_or_untrusted_device(lines):
    with pytest.raises(BindingError):
        selected_transport(lines, "local")


@pytest.mark.parametrize(
    ("inputs", "message"),
    [
        ({"android": "9"}, "wrong_android"),
        ({"version": "versionName=1.3.8-dev2"}, "wrong_agent"),
        ({"version": ""}, "wrong_agent"),
        ({"boot": "permission denied"}, "unverified_boot"),
        ({"last": DEV.replace("49", "88")}, "changed_transport"),
    ],
)
def test_changed_connection_or_slot_fails_closed(inputs, message):
    with pytest.raises(BindingError, match=message):
        probe(**inputs)


def test_transport_must_be_positive():
    with pytest.raises(BindingError):
        BoundDevice(True, ID)


def test_same_transport_different_boot_stops_before_route_processing():
    from scripts.pilot.black_russia_flow import Game

    device = object.__new__(Game)
    device.uid, device.table, device.binding = 12345, 99, probe()
    device.shell = lambda cmd: ID[:-1] + "2\n" if cmd.startswith(BOOT) else "missing"
    with pytest.raises(BindingError, match="android_boot_changed"):
        device.guard()


def test_no_half_binding():
    from scripts.pilot.black_russia_flow import main

    outcome = main(["--device", "local", "--root", ".", "--expect-android", "14", "open"])
    assert outcome == {"outcome": "halt", "reason": "missing_device_expectation"}
