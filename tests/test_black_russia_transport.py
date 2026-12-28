"""Bounded pedestrian and scooter modes use incompatible command ranges."""

import struct
from unittest.mock import patch

import pytest

from scripts.pilot.black_russia_transport import (
    PROBE,
    STOP,
    TrialError,
    packet,
    recv_exact,
    respond,
    ride_code,
    sample,
)


class Wire:
    def __init__(self, data=b""):
        self.data = bytearray(data)

    def recv_into(self, b):
        n = min(len(self.data), len(b), 4096)
        b[:n] = self.data[:n]
        del self.data[:n]
        return n

    def sendall(self, b):
        self.data.extend(b)


def test_partial_packets_and_color_order():
    w = Wire(struct.pack(">iq", 1, 456) + bytes((50, 96, 0)) * 234**2 + bytes([12]) * 3840)
    ms, h, profile = packet(w, 1)
    assert profile.shape == (3, 1280) and profile[1, 320] == 12
    assert h.shape == (234, 234, 3) and ms == 456
    assert h[43, 80].tolist() == [50, 96, 0] and len(w.data) == 0
    with pytest.raises(TrialError, match="closed"):
        recv_exact(w, 2)
    with pytest.raises(TrialError, match="order"):
        packet(Wire(struct.pack(">iq", 1, 456)), 0)


@pytest.mark.parametrize(
    "action,seq,walk",
    [
        (1, 0, True),
        (-3400, 4, True),
        (3280, 5, True),
        (1, 3, False),
        (0, 1, False),
        (0.0, 2, True),
        ((0, 5), 2, True),
        ((0, 501), 3, True),
        ((0, 180.5), 4, True),
        (True, 4, True),
        (32766.0, 1, False),
    ],
)
def test_bad_command_has_no_effect(action, seq, walk):
    w = Wire()
    with pytest.raises(TrialError):
        respond(w, seq, action, walk)
    assert not w.data


def test_probe_walk_stop_are_unambiguous():
    w = Wire()
    respond(w, 0, PROBE, False)
    respond(w, 1, (-120, 335), True)
    respond(w, 2, STOP, False)
    assert list(struct.iter_unpack(">ihH", w.data)) == [
        (0, PROBE, 250),
        (1, -120, 335),
        (2, STOP, 250),
    ]


def test_rejected_guard_never_sets_up_an_adb_forward():
    with patch("subprocess.check_output") as execute:
        with pytest.raises(TrialError, match="route_guard"):
            sample("adb", "test", lambda: False, None)
        with pytest.raises(ValueError):
            sample("adb", "test", lambda: True, None, maxsec=131)
    execute.assert_not_called()


def test_vehicle_output_requires_mode_and_a_safe_pedal_pair():
    for power in (-1, 0, 1):
        for steer in (-100, 0, 100):
            value = ride_code(power, steer)
            w = Wire()
            respond(w, 2, (value, 113), True, vehicle=True)
            assert struct.unpack(">ihH", w.data) == (2, power * 1000 + steer, 113)
            with pytest.raises(TrialError):
                respond(w, 2, (value, 113), False, vehicle=True)
    for value in (101, -899, -1101, 2000, True):
        with pytest.raises(TrialError):
            respond(Wire(), 2, (value, 105), True, vehicle=True)
    for bad in [(False, 0), (2, 0), (1, 101), (-1, True), (-1, 0.5)]:
        with pytest.raises(TrialError):
            ride_code(*bad)
    for bad in [{"walk": True, "vehicle": True}, {"ride": True}, {"vehicle": 1}]:
        with pytest.raises(TrialError, match="invalid_mode"):
            sample("adb", "test", lambda: True, None, **bad)


def test_channel_down_ends_only_our_forward(monkeypatch):
    from scripts.pilot import black_russia_transport as transport

    class Process:
        def communicate(self, timeout):
            return b"INSTRUMENTATION_RESULT: trial_state=pedal_layout\n", b""

    def closed(*args, **kwargs):
        raise TrialError("closed")

    monkeypatch.setattr(transport, "connect", closed)
    with (
        patch("subprocess.check_output", return_value=b"14020\n"),
        patch("subprocess.Popen", return_value=Process()),
        patch("subprocess.run") as cleanup,
    ):
        with pytest.raises(TrialError, match="closed .*pedal_layout") as failure:
            sample("adb", "test", lambda: True, None)
    assert failure.value.stats == {"trial_state": "pedal_layout"}
    assert cleanup.call_args.args[0] == ["adb", "-s", "test", "forward", "--remove", "tcp:14020"]


def test_restricted_view_is_vehicle_only_and_exactly_framed():
    from scripts.pilot.black_russia_transport import road_packet

    n = 544 * 320
    a = road_packet(Wire(bytes([3, 5, 7]) * n + b"next"))
    assert a.shape == (320, 544, 3)
    assert a[319, 543].tolist() == [3, 5, 7]
    with pytest.raises(TrialError, match="closed"):
        road_packet(Wire(bytes(3 * n - 1)))
    for bad in [
        {"road": True},
        {"road": 1, "vehicle": True},
        {"road": True, "walk": True, "vehicle": True},
    ]:
        with pytest.raises(TrialError, match="invalid_mode"):
            sample("adb", "test", lambda: True, None, **bad)


def test_road_and_small_telemetry_streams_negotiate_distinct_versions():
    from scripts.pilot.black_russia_transport import connect

    with patch("socket.socket") as make:
        proc = make()
        proc.poll.return_value = None
        for want, expected in [(False, 0x42525333), (True, 0x42525334)]:
            sock = connect(1234, "label", proc, road=want)
            assert sock.sendall.call_args.args[0] == struct.pack(">IH", expected, 5) + b"label"
