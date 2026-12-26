"""Pin one foreground QA run to the selected ADB transport and Android boot.

Serial aliases can change after restarting an emulator. This module never connects,
starts apps or persists device identifiers. A lost transport requires a new selection.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field

AGENT = "com.sphereplatform.agent.ldplayer.debug"
BOOT = "cat /proc/sys/kernel/random/boot_id"


class BindingError(RuntimeError):
    """Report only a short reason, without device or shell output."""


@dataclass(frozen=True)
class BoundDevice:
    transport: int
    boot: str = field(repr=False)

    def __post_init__(self):
        if type(self.transport) is not int or self.transport <= 0:
            raise BindingError("invalid_transport")
        if not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", self.boot):
            raise BindingError("unverified_boot")

    def verify(self, value: str):
        if value.strip() != self.boot:
            raise BindingError("android_boot_changed")


def adb_prefix(adb, device: str | BoundDevice):
    if isinstance(device, BoundDevice):
        return [str(adb), "-t", str(device.transport)]
    return [str(adb), "-s", device]


def selected_transport(devices: str, serial: str) -> int:
    lines = [
        parts for line in devices.splitlines() if (parts := line.split()) and parts[0] == serial
    ]
    if len(lines) != 1 or lines[0][1:2] != ["device"]:
        raise BindingError("device_missing_or_ambiguous")
    ids = [part.partition(":")[2] for part in lines[0][2:] if part.startswith("transport_id:")]
    if len(ids) != 1 or not re.fullmatch("[1-9][0-9]{0,18}", ids[0]):
        raise BindingError("invalid_transport")
    return int(ids[0])


def _read(cmd):
    return subprocess.check_output(cmd, timeout=9, stderr=subprocess.PIPE).decode(
        "utf-8", "replace"
    )


def bind(adb, serial: str, *, android: str, agent: str, read=_read) -> BoundDevice:
    """Check OS + exact Agent build using the target transport, rejecting a reconnect race."""
    if not android or not agent:
        raise BindingError("missing_device_expectation")

    def select():
        return selected_transport(read([str(adb), "devices", "-l"]), serial)

    transport = select()
    prefix = [str(adb), "-t", str(transport), "shell"]

    def query(command):
        return read(prefix + [command]).strip()

    if query("getprop ro.build.version.release") != android:
        raise BindingError("wrong_android")
    versions = [
        s.strip()
        for s in query("dumpsys package " + AGENT + " | grep 'versionName='").splitlines()
        if s.strip()
    ]
    if versions != ["versionName=" + agent]:
        raise BindingError("wrong_agent")
    device = BoundDevice(transport, query(BOOT))
    if select() != transport:
        raise BindingError("changed_transport")
    return device
