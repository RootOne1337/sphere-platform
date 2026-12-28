"""Short-lived local QA instrument. No TCP listener outside the adb process."""

import re
import secrets
import socket
import struct
import subprocess as sp
import threading
import time

import numpy as np

from .black_russia_session import BoundDevice, adb_prefix

PROBE = 32766
STOP = 32767
COMPONENT = "com.sphereplatform.pilot.stridetest/com.sphereplatform.pilot.brqa.Stride"


class TrialError(RuntimeError):
    """The device may still have sent counters after a broken frame transfer."""

    def __init__(self, message, *, stats=None):
        super().__init__(message)
        self.stats = dict(stats or {})


class ThrottleFault(TrialError):
    """Native gas indicator stayed on after a confirmed release attempt."""


def recv_exact(sock, size):
    buf = bytearray(size)
    dst = memoryview(buf)
    while dst:
        n = sock.recv_into(dst)
        if not n:
            raise TrialError("closed")
        dst = dst[n:]
    return buf


def packet(sock, expected):
    frame_id, millis = struct.unpack(">iq", recv_exact(sock, 12))
    if frame_id != expected:
        raise TrialError("order")
    pixels = recv_exact(sock, 234 * 234 * 3)
    profile = recv_exact(sock, 3 * 1280)
    return (
        millis,
        np.frombuffer(pixels, np.uint8).reshape((234, 234, 3)),
        np.frombuffer(profile, np.uint8).reshape(3, 1280),
    )


def ride_code(pedal: int, steer: int):
    """Fixed scooter axes. Positive steering is screen right."""
    if (
        type(pedal) is not int
        or pedal not in (-1, 0, 1)
        or type(steer) is not int
        or abs(steer) > 100
    ):
        raise TrialError("invalid_ride")
    return 1000 * pedal + steer


def respond(sock, seq, cmd, walk, *, vehicle=False):
    period = 250
    if isinstance(cmd, tuple):
        cmd, period = cmd
    low, high = (72, 260) if vehicle else (170, 500)
    if type(period) is not int or not low <= period <= high:
        raise TrialError("cadence")
    if type(cmd) is not int:
        raise TrialError("unsafe_command")
    if cmd not in (PROBE, STOP):
        if not walk or seq < 1 or abs(cmd) > 3200:
            raise TrialError("unsafe_command")
        if vehicle and min(abs(cmd - k) for k in (-1000, 0, 1000)) > 100:
            raise TrialError("invalid_ride")
    sock.sendall(struct.pack(">ihH", seq, cmd, period))


def road_packet(sock):
    # Central 1088x640 region only, 2x2 box filter on the test device.
    pixels = recv_exact(sock, 544 * 320 * 3)
    return np.frombuffer(pixels, np.uint8).reshape((320, 544, 3))


def connect(port, label, proc, *, road=False):
    end = time.monotonic() + 4
    while time.monotonic() < end and proc.poll() is None:
        sock = socket.socket()
        sock.settimeout(1.7)
        try:
            sock.connect(("127.0.0.1", port))
            version = 0x42525334 if road else 0x42525333
            sock.sendall(struct.pack(">IH", version, len(label)) + label.encode("ascii"))
            if sock.recv(1, socket.MSG_PEEK):
                return sock
        except OSError:
            pass
        sock.close()
        time.sleep(0.06)
    raise TrialError("no_instrument")


def require_throttle_guard(prefix, serial):
    if not isinstance(serial, BoundDevice):
        raise TrialError("bound_ride_required")
    pkg = COMPONENT.partition("/")[0]
    reply = sp.check_output(
        prefix + ["shell", "pm list packages --show-versioncode " + pkg], timeout=4, stderr=sp.PIPE
    )
    if reply.strip() != f"package:{pkg} versionCode:10306".encode():
        raise TrialError("throttle_guard_required")


def sample(
    adb, serial, guard, callback, *, walk=False, maxsec=100, vehicle=False, ride=False, road=False
):
    """Call a driver only while the driver guard and the Android checks pass."""
    if (
        type(vehicle) is not bool
        or type(ride) is not bool
        or type(walk) is not bool
        or type(road) is not bool
        or (road and not vehicle)
        or (walk and vehicle)
        or (ride and not vehicle)
    ):
        raise TrialError("invalid_mode")
    mode = ("ride" if ride else "ride_probe") if vehicle else ("walk" if walk else "probe")
    if road:
        mode = "road" if ride else "road_probe"
    if not (0 < maxsec <= 130):
        raise ValueError("time_bound")
    if guard() is False:
        raise TrialError("route_guard")
    label = secrets.token_hex(16)
    prefix = adb_prefix(adb, serial)
    if ride:
        require_throttle_guard(prefix, serial)
    port = (
        sp.check_output(
            prefix + ["forward", "tcp:0", "localabstract:sphere-path-" + label], timeout=4
        )
        .decode()
        .strip()
    )
    if not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise TrialError("forward")
    proc = None
    finished = threading.Event()
    lost = threading.Event()
    fresh = [time.monotonic()]

    def check():
        while not finished.wait(0.8):
            try:
                if guard() is False:
                    lost.set()
                    break
                fresh[0] = time.monotonic()
            except Exception:
                lost.set()
                break

    th = threading.Thread(target=check, daemon=True)
    failure = None
    stats = {}
    try:
        proc = sp.Popen(
            prefix
            + [
                "shell",
                "am",
                "instrument",
                "-w",
                "-e",
                "trial",
                label,
                "-e",
                "operation",
                mode,
                COMPONENT,
            ],
            stdout=sp.PIPE,
            stderr=sp.PIPE,
        )
        th.start()
        with connect(int(port), label, proc, road=road) as sock:
            t0 = time.monotonic()
            prev = -1
            moves = 0
            for seq in range(1450):
                ms, roi, profile = packet(sock, seq)
                if ms <= prev or (prev >= 0 and ms - prev > 850):
                    raise TrialError("frame_time")
                prev = ms
                if lost.is_set() or time.monotonic() - fresh[0] > 2.4:
                    raise TrialError("route_guard")
                if vehicle:
                    gauge = np.frombuffer(recv_exact(sock, 80 * 40), np.uint8).reshape((40, 80))
                    if road:
                        cmd = callback(seq, ms, roi, profile, gauge, road_packet(sock))
                    else:
                        cmd = callback(seq, ms, roi, profile, gauge)
                else:
                    cmd = callback(seq, ms, roi, profile)
                if lost.is_set() or time.monotonic() - fresh[0] > 2.4:
                    raise TrialError("route_guard")
                if time.monotonic() - t0 >= maxsec:
                    respond(sock, seq, STOP, walk or ride, vehicle=vehicle)
                    raise TrialError("timeout")
                respond(sock, seq, cmd, walk or ride, vehicle=vehicle)
                if cmd == STOP or (isinstance(cmd, tuple) and cmd[0] == STOP):
                    break
                val = cmd[0] if isinstance(cmd, tuple) else cmd
                if val != PROBE:
                    moves += 1
            else:
                raise TrialError("frame_limit")
    except (TrialError, OSError) as exc:
        failure = exc
    finally:
        finished.set()
        try:
            sp.run(
                prefix + ["forward", "--remove", "tcp:" + port],
                capture_output=True,
                timeout=4,
                check=True,
            )
        finally:
            if proc is not None:
                try:
                    output = proc.communicate(timeout=6)[0].decode(errors="replace")
                    stats = dict(
                        re.findall(
                            r"(?:INSTRUMENTATION_RESULT: )?"
                            r"(trial_state|frames|moves|gas_state|gas_inhibited|gas_starts|gas_dark|gas_tail_ms"
                            r"|gas_relights|gas_before_relit|gas_relit_ms|gas_fault"
                            r"|stick_starts|stick_seen|stick_centre)"
                            r"=([a-z0-9_]+)",
                            output,
                        )
                    )
                except sp.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                    raise TrialError("cleanup")
            if th.ident is not None:
                th.join(3.0)
    if ride and stats.get("trial_state") == "gas_stuck" and stats.get("gas_state") == "stuck":
        raise ThrottleFault("gas_stuck", stats=stats)
    if failure is not None:
        reason = stats.get("trial_state", "unavailable")
        raise TrialError(f"{failure} ({reason})", stats=stats) from failure
    if (
        stats.get("trial_state") != "released"
        or stats.get("frames") != str(seq + 1)
        or stats.get("moves") != str(moves)
        or (ride and stats.get("gas_state") not in {"off", "unused"})
    ):
        raise TrialError("bad_release", stats=stats)
    return stats
