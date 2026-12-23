"""Report app/service state on explicitly selected, already connected local emulators.

No connect, install, screenshots, logcat, app launches, privilege requests or changes.
Observe service and virtual display state. Use the site to confirm delivery to a viewer.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PACKAGE = "com.sphereplatform.agent.ldplayer.debug"
SERVICE = "com.sphereplatform.agent.service.SphereAgentService"
PROJECTION = "com.sphereplatform.agent.streaming.ScreenCaptureService"
# Keep the raw dumps on Android. Never return configuration, intents or shell errors.
READ_STATE = (
    "getprop ro.build.version.sdk; "
    f"dumpsys package {PACKAGE} | grep -E 'versionCode=|POST_NOTIFICATIONS:|Unable to find package'; "
    "echo SPHERE_SERVICES; "
    f"services=$(dumpsys activity services {PACKAGE} | "
    "grep -E 'ServiceRecord|isForeground=|ACTIVITY MANAGER SERVICES'); "
    'echo "$services"; '
    # Avoid an additional dumpsys on devices without a screen session. Filter the
    # display name and its owner on the device. Never export other display details.
    f'case "$services" in *{PROJECTION}*) '
    "echo SPHERE_DISPLAY; "
    "dumpsys display | grep -F 'DisplayDeviceInfo{\"SphereCapture\":' | "
    f"grep -F 'owner {PACKAGE} ' | grep -Eo 'state (ON|OFF)[, }}]';; esac; "
    "echo SPHERE_END"
)


def local_serial(value: str) -> str:
    match = re.fullmatch(r"(?:emulator-|127\.0\.0\.1:)([1-9][0-9]{0,4})", value)
    if not match or int(match[1]) > 65535:
        raise argparse.ArgumentTypeError("Use a local emulator serial or loopback ADB port")
    return value


def invoke(adb: Path, *args: str) -> str:
    process = subprocess.run(
        [str(adb), *args],
        capture_output=True,
        timeout=12,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return process.stdout.decode("utf-8", errors="replace")


def listed_emulators(listing: str) -> list[str]:
    """Automatic selection deliberately excludes USB, Wi-Fi and loopback aliases."""
    return [
        local_serial(m[1])
        for line in listing.splitlines()
        if (m := re.fullmatch(r"(emulator-\d+)\s+device\s*", line))
    ]


def parse_state(text: str) -> dict:
    header, separator, body = text.strip().partition("SPHERE_SERVICES")
    end = body.strip().endswith("SPHERE_END")
    api = re.match(r"^(\d+)\s", header)
    if not (separator and api and end):
        return {"state": "unknown"}
    row = {"api": int(api[1])}
    version = re.search(r"\bversionCode=(\d+)\b", header)
    if not version:
        return {**row, "state": "absent" if "Unable to find package" in header else "unknown"}
    row["version_code"] = int(version[1])
    permission = re.search(r"POST_NOTIFICATIONS:\s+granted=(true|false)\b", header)
    row["notification_permission"] = (
        "legacy"
        if row["api"] < 33
        else "unknown"
        if not permission
        else "granted"
        if permission[1] == "true"
        else "denied"
    )
    if "ACTIVITY MANAGER SERVICES" not in body and "ServiceRecord{" not in body:
        return {**row, "state": "unknown"}
    body, _, display = body.partition("SPHERE_DISPLAY")
    foreground = set()
    for block in body.split("ServiceRecord{")[1:]:
        component = block.split("}", 1)[0].split()
        if not component or not re.search(r"\bisForeground=true\b", block):
            continue
        # Newer releases append a client field (c:...) after the component.
        # Read the service itself, never a package mentioned by the client.
        name = next((token for token in component if "/" in token), "")
        if name.startswith(PACKAGE + "/"):
            foreground.add(name.split("/", 1)[1])
    row["agent_service"] = SERVICE in foreground
    row["screen_service"] = PROJECTION in foreground
    if row["screen_service"]:
        state = "screen_session"
        # Display power is a local observation, not a frame or network receipt.
        # Unrecognized vendor formats and overlapping records stay inconclusive.
        lines = [line.strip() for line in display.splitlines() if line.strip()]
        match = re.fullmatch(r"state (ON|OFF)[, }]?", lines[0]) if len(lines) == 2 else None
        row["display_state"] = match[1] if match and lines[1] == "SPHERE_END" else "unknown"
    elif not row["agent_service"]:
        state = "no_foreground_agent"
    elif row["notification_permission"] == "denied":
        state = "notifications_denied"
    else:
        state = "no_screen_session"
    return {**row, "state": state}


def inspect(adb: Path, serial: str) -> dict:
    local_serial(serial)
    try:
        return {"serial": serial, **parse_state(invoke(adb, "-s", serial, "shell", READ_STATE))}
    except (OSError, subprocess.SubprocessError):
        return {"serial": serial, "state": "unreachable"}


def survey(adb: Path, serials: list[str], workers: int = 3) -> dict:
    targets = list(dict.fromkeys(local_serial(x) for x in serials))
    if not 1 <= workers <= 6 or not 1 <= len(targets) <= 500:
        raise ValueError("Select 1–500 local targets and 1–6 workers")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(lambda serial: inspect(adb, serial), targets))
    return {
        "package": PACKAGE,
        "counts": dict(Counter(x["state"] for x in rows)),
        "display_counts": dict(Counter(x["display_state"] for x in rows if "display_state" in x)),
        "emulators": rows,
    }


def totals(report: dict) -> dict:
    """Return only independent fleet counts, without serials or per-device records."""
    devices = report["emulators"]
    return {
        "total": len(devices),
        "counts": report["counts"],
        "display_counts": report["display_counts"],
        "api_counts": dict(Counter(str(row.get("api", "unknown")) for row in devices)),
        "version_counts": dict(Counter(str(row.get("version_code", "unknown")) for row in devices)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", type=Path, required=True, help="Path to Android SDK adb")
    parser.add_argument(
        "--counts-only", action="store_true", help="Omit device identifiers and individual records"
    )
    parser.add_argument("--workers", type=int, default=3, choices=range(1, 7))
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--serial", action="append", type=local_serial)
    selection.add_argument(
        "--local-emulators", action="store_true", help="Connected emulator-N serials only"
    )
    args = parser.parse_args()
    if not args.adb.is_file() or args.adb.name.lower() not in ("adb", "adb.exe"):
        parser.error("Provide the installed adb executable")
    try:
        serials = args.serial or listed_emulators(invoke(args.adb, "devices"))
        report = survey(args.adb.resolve(), serials, args.workers)
    except (OSError, ValueError, subprocess.SubprocessError, argparse.ArgumentTypeError):
        parser.error("Check the adb path and select 1–500 connected local emulators")
    print(json.dumps(totals(report) if args.counts_only else report, ensure_ascii=True, indent=2))
    return int(any(k in report["counts"] for k in ("unknown", "unreachable")))


if __name__ == "__main__":
    raise SystemExit(main())
