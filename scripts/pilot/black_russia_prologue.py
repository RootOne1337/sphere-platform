"""Inspect one operator-selected LDPlayer or explicitly exit the recognized first quest once.

This command never launches the game, creates an account, reconnects or runs in the background.
It needs operator-supplied local reference frames. No screen captures are saved.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np

if __package__:
    from .black_russia_session import BoundDevice, adb_prefix
    from .black_russia_ui_state import frame, inspect
    from .black_russia_xpath import PACKAGE
else:
    from black_russia_session import BoundDevice, adb_prefix
    from black_russia_ui_state import frame, inspect
    from black_russia_xpath import PACKAGE

# Exact centers measured on the 16.124.0 prologue. Only these four transitions can send input.
STEPS = {
    "tutorial_visible": ((1851, 67), {"quest_restart_selected", "quest_stop_selected"}),
    "quest_restart_selected": ((917, 547), {"quest_stop_selected"}),
    "quest_stop_selected": ((822, 633), {"event_center", "world_hud"}),
    "event_center": ((1840, 57), {"world_hud"}),
}
SIZES = {(1920, 1080), (1280, 720)}


def guarded_route(route: str, table: str, ipv6: str) -> bool:
    route_ok = re.search(r"\bdev tun0 table [0-9]+\b", route)
    lines = table.splitlines()
    default = any(line.strip().startswith("default dev tun0 ") for line in lines)
    drop = any(line.strip().startswith("blackhole default") for line in lines)
    return bool(route_ok and default and drop and "unreachable default" in ipv6)


class Live:
    def __init__(self, adb: str, serial: str | BoundDevice, references: Path):
        self.adb = adb_prefix(adb, serial)
        self.tutorial = frame(references / "tutorial.png")
        self.disconnected = frame(references / "disconnected.png")
        self.panels = {
            k: frame(references / f"{k}.png") for k in ("menu", "events", "world", "lobby")
        }
        if (
            inspect(self.tutorial, self.disconnected, self.tutorial, panels=self.panels)["state"]
            != "tutorial_visible"
        ):
            raise ValueError("Invalid tutorial calibration")
        if (
            inspect(self.tutorial, self.disconnected, self.disconnected, panels=self.panels)[
                "state"
            ]
            != "disconnected_banner"
        ):
            raise ValueError("Invalid disconnect calibration")
        for panel, expected in {
            "menu": "quest_restart_selected",
            "events": "event_center",
            "world": "world_hud",
            "lobby": "guest_lobby",
        }.items():
            if (
                inspect(self.tutorial, self.disconnected, self.panels[panel], panels=self.panels)[
                    "state"
                ]
                != expected
            ):
                raise ValueError("Mismatched panel references")

    def read(self, *args: str) -> bytes:
        return subprocess.run(
            self.adb + list(args), check=True, capture_output=True, timeout=9
        ).stdout

    def shell(self, command: str) -> str:
        return self.read("shell", command).decode("utf-8", errors="replace").strip()

    def guard(self) -> None:
        package = self.shell(f"pm list packages -U {PACKAGE}")
        uid = re.fullmatch(r"package:com\.br\.top uid:(\d+)", package)
        if (
            not uid
            or self.shell(f"dumpsys package {PACKAGE} | grep versionName | head -1")
            != "versionName=16.124.0"
        ):
            raise ValueError("Unverified build")
        # A local routing lookup does not send a probe to the network.
        route = self.shell(f"ip -4 route get 1.1.1.1 uid {uid[1]}")
        table = re.search(r"\bdev tun0 table ([0-9]+)\b", route)
        if not table or not guarded_route(
            route,
            self.shell(f"ip -4 route show table {table[1]}"),
            self.shell("ip -6 route show table tun0 | grep default"),
        ):
            raise ValueError("Unverified tunnel route")
        focus = self.shell("dumpsys -t 4 window | grep 'mCurrentFocus=Window'")
        if len(focus.splitlines()) != 1 or f" u0 {PACKAGE}/" not in focus:
            raise ValueError("Game is not the sole focused window")

    def observe(self) -> tuple[str, tuple[int, int]]:
        self.guard()
        raw = self.read("exec-out", "screencap", "-p")
        if not raw.startswith(b"\x89PNG") or len(raw) > 16 * 1024 * 1024:
            raise ValueError("Invalid frame")
        sample = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
        if sample is None or sample.shape[::-1] not in SIZES:
            raise ValueError("Unverified display geometry")
        image = cv2.resize(sample, (1920, 1080), interpolation=cv2.INTER_LINEAR)
        return inspect(self.tutorial, self.disconnected, image, panels=self.panels)[
            "state"
        ], sample.shape[::-1]

    def tap(self, x: int, y: int) -> None:
        # Never retry a timed out input. The device may have received it.
        self.guard()
        self.shell(f"input tap {x} {y}")


def exit_once(device, *, enabled=False, clock=time.monotonic, delay=time.sleep) -> dict:
    state, size = device.observe()
    trace = [state]
    result = {"observed": trace, "actions": [], "outcome": "observation"}
    if not enabled or state not in {
        "tutorial_visible",
        "quest_restart_selected",
        "quest_stop_selected",
    }:
        return result
    if size not in SIZES:
        raise ValueError("Unverified size")
    # The event center is dismissible only after this run confirmed the prologue choice.
    while state in STEPS and len(result["actions"]) < len(STEPS):
        (x, y), next_states = STEPS[state]
        if state in result["actions"] or device.observe() != (state, size):
            result["outcome"] = "unstable"
            return result
        device.tap(round(x * size[0] / 1920), round(y * size[1] / 1080))
        result["actions"].append(state)
        deadline = clock() + (90 if state == "quest_stop_selected" else 8)
        while True:
            delay(0.55 if state != "quest_stop_selected" else 1.5)
            new, geometry = device.observe()
            if trace[-1] != new:
                trace.append(new)
            if geometry != size or clock() > deadline:
                result["outcome"] = "unconfirmed"
                return result
            if new in next_states:
                state = new
                break
            if new == state or (state == "quest_stop_selected" and new == "unknown"):
                continue
            result["outcome"] = "unexpected_screen"
            return result
    result["outcome"] = "world_hud_observed" if state == "world_hud" else "unconfirmed"
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--device", required=True, help="One exact ADB serial")
    parser.add_argument("--references", type=Path, required=True)
    parser.add_argument("--exit-prologue", action="store_true", help="Allow one verified exit")
    args = parser.parse_args()
    try:
        device = Live(args.adb, args.device, args.references)
        result = exit_once(device, enabled=args.exit_prologue)
    except (ValueError, OSError, subprocess.SubprocessError, cv2.error):
        parser.error("Observation interrupted. Check references, focus, version and VPN. No retry.")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
