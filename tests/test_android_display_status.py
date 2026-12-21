from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.pilot import android_display_status as status


def dump(api=34, notification="true", agent=True, screen=False):
    lines = [str(api), "versionCode=10302 minSdk=21 targetSdk=35"]
    if notification:
        lines.append(
            " android.permission.POST_NOTIFICATIONS: granted=" + notification + ", flags=[]"
        )
    lines += ["SPHERE_SERVICES", "ACTIVITY MANAGER SERVICES (dumpsys activity services)"]
    for service, live in ((status.SERVICE, agent), (status.PROJECTION, screen)):
        lines.append("  * ServiceRecord{abc u0 " + status.PACKAGE + "/" + service + "}")
        lines.append("    isForeground=" + ("true" if live else "false"))
    return "\r\n".join([*lines, "SPHERE_END", ""])


@pytest.mark.parametrize(
    "value",
    [
        "",
        "emulator-0",
        "127.0.0.1:65536",
        "127.0.0.1:1;ls",
        "emulator-1\n",
        "-d",
        "10.0.0.1:5555",
        "USB1234",
    ],
)
def test_scopes_inspection_to_explicit_local_targets(value):
    with pytest.raises(argparse.ArgumentTypeError):
        status.local_serial(value)


def test_discovery_avoids_external_targets_and_duplicate_aliases():
    text = "List of devices attached\nemulator-5554\tdevice\nemulator-5556\toffline\n"
    text += "127.0.0.1:5555 device\nphone\tdevice\n10.0.0.1:5555 device\n"
    assert status.listed_emulators(text) == ["emulator-5554"]
    assert status.local_serial("127.0.0.1:5555") == "127.0.0.1:5555"


def test_services_and_notification_results_are_independent():
    state = status.parse_state(dump(screen=True))
    assert state["state"] == "screen_session" and state["screen_service"] and state["agent_service"]
    assert "streaming" not in state and "online" not in state
    assert status.parse_state(dump(notification="false"))["state"] == "notifications_denied"
    assert (
        status.parse_state(dump(api=28, notification=None))["notification_permission"] == "legacy"
    )
    assert status.parse_state(dump())["state"] == "no_screen_session"
    assert status.parse_state(dump(agent=False))["state"] == "no_foreground_agent"
    assert status.parse_state(dump(notification=None))["notification_permission"] == "unknown"


def test_truncated_or_absent_and_unrelated_services():
    assert status.parse_state(dump()[:-9]) == {"state": "unknown"}
    assert (
        status.parse_state("34\nUnable to find package\nSPHERE_SERVICES\nSPHERE_END")["state"]
        == "absent"
    )
    unrelated = dump(screen=True).replace(status.PACKAGE + "/", "other.app/")
    assert status.parse_state(unrelated)["state"] == "no_foreground_agent"


def test_timeout_is_redacted_and_does_not_cancel_next_inspection():
    error = subprocess.TimeoutExpired("sensitive-stderr", 5)
    with patch.object(status, "invoke", side_effect=[error, dump()]) as call:
        result = status.survey(Path("adb"), ["emulator-5554", "emulator-5554", "emulator-5556"], 1)
    assert result["counts"] == {"unreachable": 1, "no_screen_session": 1}
    assert call.call_count == 2 and "sensitive-stderr" not in str(result)
    assert call.call_args.args[1:] == ("-s", "emulator-5556", "shell", status.READ_STATE)


def test_simulated_fleet_is_bounded():
    targets = [f"emulator-{5554 + 2 * i}" for i in range(500)]
    with patch.object(status, "invoke", return_value=dump()) as call:
        assert status.survey(Path("adb"), targets)["counts"] == {"no_screen_session": 500}
        with pytest.raises(ValueError):
            status.survey(Path("adb"), targets + ["emulator-9999"])
        with pytest.raises(ValueError):
            status.survey(Path("adb"), targets, workers=7)
    assert call.call_count == 500
