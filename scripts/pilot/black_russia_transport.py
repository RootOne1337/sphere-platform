"""Short-lived local QA instrument. No TCP listener outside the adb process."""

import re
import secrets
import socket
import struct
import subprocess as sp
import threading
import time

import numpy as np

PROBE = 32766
STOP = 32767
COMPONENT = "com.sphereplatform.pilot.stridetest/com.sphereplatform.pilot.brqa.Stride"


class TrialError(RuntimeError):
    pass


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


def respond(sock, seq, cmd, walk):
    period = 250
    if isinstance(cmd, tuple):
        cmd, period = cmd
    if type(period) is not int or not 170 <= period <= 500:
        raise TrialError("cadence")
    if type(cmd) is not int:
        raise TrialError("unsafe_command")
    if cmd not in (PROBE, STOP):
        if not walk or seq < 1 or abs(cmd) > 3200:
            raise TrialError("unsafe_command")
    sock.sendall(struct.pack(">ihH", seq, cmd, period))


def connect(port, label, proc):
    end = time.monotonic() + 4
    while time.monotonic() < end and proc.poll() is None:
        sock = socket.socket()
        sock.settimeout(1.7)
        try:
            sock.connect(("127.0.0.1", port))
            sock.sendall(struct.pack(">IH", 0x42525333, len(label)) + label.encode("ascii"))
            if sock.recv(1, socket.MSG_PEEK):
                return sock
        except OSError:
            pass
        sock.close()
        time.sleep(0.06)
    raise TrialError("no_instrument")


def sample(adb, serial, guard, callback, *, walk=False, maxsec=100):
    """Call a driver only while the driver guard and the Android checks pass."""
    if not (0 < maxsec <= 130):
        raise ValueError("time_bound")
    if guard() is False:
        raise TrialError("route_guard")
    label = secrets.token_hex(16)
    prefix = [str(adb), "-s", serial]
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
                "walk" if walk else "probe",
                COMPONENT,
            ],
            stdout=sp.PIPE,
            stderr=sp.PIPE,
        )
        th.start()
        with connect(int(port), label, proc) as sock:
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
                cmd = callback(seq, ms, roi, profile)
                if lost.is_set() or time.monotonic() - fresh[0] > 2.4:
                    raise TrialError("route_guard")
                if time.monotonic() - t0 >= maxsec:
                    respond(sock, seq, STOP, walk)
                    raise TrialError("timeout")
                respond(sock, seq, cmd, walk)
                if cmd == STOP or (isinstance(cmd, tuple) and cmd[0] == STOP):
                    break
                val = cmd[0] if isinstance(cmd, tuple) else cmd
                if val != PROBE:
                    moves += 1
            else:
                raise TrialError("frame_limit")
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
                            r"(?:INSTRUMENTATION_RESULT: )?(trial_state|frames|moves)=([a-z0-9_]+)",
                            output,
                        )
                    )
                except sp.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                    raise TrialError("cleanup")
            if th.ident is not None:
                th.join(3.0)
    if (
        stats.get("trial_state") != "released"
        or stats.get("frames") != str(seq + 1)
        or stats.get("moves") != str(moves)
    ):
        raise TrialError("bad_release")
    return stats
